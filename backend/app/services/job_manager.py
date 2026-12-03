"""Persistent background jobs with two lanes: 'gpu' (one worker, sequential inference) and 'io' (network work)."""
from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
from typing import Callable

from .. import db

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    pass


class EventBus:
    """Fan-out of events to SSE subscribers. publish() is safe to call from any thread."""

    def __init__(self) -> None:
        self._subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue]:
        sub = (asyncio.get_running_loop(), asyncio.Queue(maxsize=500))
        with self._lock:
            self._subs.add(sub)
        return sub

    def unsubscribe(self, sub) -> None:
        with self._lock:
            self._subs.discard(sub)

    def publish(self, event: dict) -> None:
        with self._lock:
            subs = list(self._subs)
        for loop, q in subs:
            def put(q=q):
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    pass
            try:
                loop.call_soon_threadsafe(put)
            except RuntimeError:       # loop closed
                self.unsubscribe((loop, q))


bus = EventBus()


def serialize(row: dict, detail: bool = False) -> dict:
    result = json.loads(row.get("result") or "{}")
    out = {k: v for k, v in row.items() if k not in ("payload", "result", "cancel_requested")}
    out["cancel_requested"] = bool(row.get("cancel_requested"))
    out["failed"] = result.get("failed", {})
    out["asset_ids"] = result.get("assets", [])
    out["video_ids"] = result.get("videos", [])
    out["output_dir"] = result.get("output_dir")
    out["can_retry"] = (row["status"] in ("failed", "cancelled")
                        or (row["status"] == "completed" and row.get("failed_items", 0) > 0))
    out["can_cancel"] = row["status"] in ("queued", "running")
    if detail:
        out["payload"] = json.loads(row.get("payload") or "{}")
    return out


class JobContext:
    def __init__(self, mgr: "JobManager", row: dict):
        self.mgr = mgr
        self.id: int = row["id"]
        self.project_id: int | None = row["project_id"]
        self.payload: dict = json.loads(row["payload"] or "{}")
        self.result: dict = json.loads(row["result"] or "{}")
        self.total: int = row["total_items"]
        self.lock = threading.Lock()
        self.done = len(self.result.get("done", []))
        self.failed = 0
        self.result["failed"] = {}

    def cancelled(self) -> bool:
        return bool(db.scalar("SELECT cancel_requested FROM jobs WHERE id=?", (self.id,)))

    def check_cancel(self) -> None:
        if self.cancelled():
            raise JobCancelled()

    def set_total(self, n: int) -> None:
        self.total = n
        self.flush(total_items=n)

    def flush(self, **extra) -> None:
        processed = self.done + self.failed
        progress = round(min(1.0, processed / self.total), 4) if self.total else 0.0
        fields = {"progress": progress, "done_items": self.done, "failed_items": self.failed,
                  "result": json.dumps(self.result)}
        fields.update(extra)
        db.update("jobs", self.id, **fields)
        row = db.row("SELECT * FROM jobs WHERE id=?", (self.id,))
        if row:
            bus.publish({"type": "job", "job": serialize(row)})

    def current(self, text: str) -> None:
        with self.lock:
            self.flush(current_item=text[:300])

    def item_done(self, key: str, asset_id: int | None = None) -> None:
        with self.lock:
            self.result.setdefault("done", []).append(key)
            if asset_id is not None and asset_id not in self.result.setdefault("assets", []):
                self.result["assets"].append(asset_id)
            self.done += 1
            self.flush()

    def item_failed(self, key: str, message: str) -> None:
        with self.lock:
            self.result["failed"][key] = message[:500]
            self.failed += 1
            self.flush()


class JobManager:
    def __init__(self) -> None:
        self.handlers: dict[str, tuple[str, Callable[[JobContext], None]]] = {}
        self.lanes: dict[str, queue.Queue] = {"gpu": queue.Queue(), "io": queue.Queue()}
        self._started = False

    def register(self, job_type: str, lane: str, fn: Callable[[JobContext], None]) -> None:
        self.handlers[job_type] = (lane, fn)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        # Recover from a previous run: interrupted jobs can be retried, queued jobs resume.
        db.run("UPDATE jobs SET status='failed', error_message='Interrupted: the application was closed while this job ran', "
               "completed_at=? WHERE status='running'", (db.now(),))
        for r in db.rows("SELECT id, job_type FROM jobs WHERE status='queued' ORDER BY id"):
            if r["job_type"] in self.handlers:
                self.lanes[self.handlers[r["job_type"]][0]].put(r["id"])
        for lane, n in (("gpu", 1), ("io", 2)):
            for i in range(n):
                threading.Thread(target=self._worker, args=(lane,), name=f"job-{lane}-{i}", daemon=True).start()

    def submit(self, job_type: str, payload: dict, *, project_id: int | None, title: str, total: int = 0) -> int:
        if job_type not in self.handlers:
            raise ValueError(f"Unknown job type {job_type}")
        jid = db.run("INSERT INTO jobs(project_id,job_type,title,status,total_items,payload,created_at) VALUES(?,?,?,?,?,?,?)",
                     (project_id, job_type, title, "queued", total, json.dumps(payload), db.now()))
        self.lanes[self.handlers[job_type][0]].put(jid)
        self._announce(jid)
        return jid

    def _announce(self, jid: int) -> None:
        row = db.row("SELECT * FROM jobs WHERE id=?", (jid,))
        if row:
            bus.publish({"type": "job", "job": serialize(row)})

    def cancel(self, jid: int) -> dict | None:
        row = db.row("SELECT * FROM jobs WHERE id=?", (jid,))
        if not row:
            return None
        if row["status"] == "queued":
            db.update("jobs", jid, status="cancelled", completed_at=db.now(), error_message="Cancelled before it started")
        elif row["status"] == "running":
            db.update("jobs", jid, cancel_requested=1)
        self._announce(jid)
        return db.row("SELECT * FROM jobs WHERE id=?", (jid,))

    def retry(self, jid: int) -> dict | None:
        row = db.row("SELECT * FROM jobs WHERE id=?", (jid,))
        if not row:
            return None
        if not serialize(row)["can_retry"]:
            raise ValueError("Only failed, cancelled or partially failed jobs can be retried")
        db.update("jobs", jid, status="queued", cancel_requested=0, error_message=None, completed_at=None, current_item=None)
        self.lanes[self.handlers[row["job_type"]][0]].put(jid)
        self._announce(jid)
        return db.row("SELECT * FROM jobs WHERE id=?", (jid,))

    def _worker(self, lane: str) -> None:
        q = self.lanes[lane]
        while True:
            jid = q.get()
            try:
                self._run(jid)
            except Exception:
                log.exception("Job %s crashed the worker loop", jid)

    def _run(self, jid: int) -> None:
        row = db.row("SELECT * FROM jobs WHERE id=?", (jid,))
        if not row or row["status"] != "queued":
            return                                          # cancelled while waiting
        db.update("jobs", jid, status="running", started_at=row["started_at"] or db.now())
        ctx = JobContext(self, db.row("SELECT * FROM jobs WHERE id=?", (jid,)))
        status, error = "completed", None
        try:
            self.handlers[row["job_type"]][1](ctx)
            if ctx.failed and not ctx.done:
                status = "failed"
                error = next(iter(ctx.result["failed"].values()), "All items failed")
                if ctx.failed > 1:
                    error += f" (+{ctx.failed - 1} more)"
            elif ctx.failed:
                status = "completed"
                error = f"{ctx.failed} of {ctx.total} item(s) failed; see details and retry"
        except JobCancelled:
            status, error = "cancelled", "Cancelled by user"
        except Exception as e:
            log.exception("Job %s failed", jid)
            status, error = "failed", str(e) or type(e).__name__
        with ctx.lock:
            ctx.flush(status=status, error_message=error, current_item=None, completed_at=db.now(),
                      **({"progress": 1.0} if status == "completed" else {}))


manager = JobManager()
