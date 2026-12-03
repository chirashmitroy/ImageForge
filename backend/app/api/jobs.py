from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from .. import config, db
from ..services.job_manager import bus, manager, serialize

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs")
def list_jobs(status: str | None = None, limit: int = 100):
    where, args = "", []
    if status:
        statuses = [s for s in status.split(",") if s]
        where = f"WHERE status IN ({','.join('?' * len(statuses))})"
        args = statuses
    rows = db.rows(f"SELECT * FROM jobs {where} ORDER BY id DESC LIMIT ?", [*args, max(1, min(limit, 500))])
    return [serialize(r) for r in rows]


@router.get("/jobs/{job_id}")
def get_job(job_id: int):
    r = db.row("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not r:
        raise HTTPException(404, "Job not found")
    return serialize(r, detail=True)


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: int):
    r = manager.cancel(job_id)
    if not r:
        raise HTTPException(404, "Job not found")
    return serialize(r)


@router.post("/jobs/{job_id}/retry")
def retry(job_id: int):
    try:
        r = manager.retry(job_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not r:
        raise HTTPException(404, "Job not found")
    return serialize(r)


@router.delete("/jobs")
def clear(include_failed: bool = False, confirm: bool = False):
    if not confirm:
        raise HTTPException(400, "Clearing history requires confirm=true")
    statuses = ["completed", "cancelled"] + (["failed"] if include_failed else [])
    q = ",".join("?" * len(statuses))
    for r in db.rows(f"SELECT c.id FROM candidates c JOIN scans s ON s.id=c.scan_id JOIN jobs j ON j.id=s.job_id "
                     f"WHERE j.status IN ({q})", statuses):
        for suffix in (".bin", ".thumb.webp"):
            (config.CANDIDATE_CACHE_DIR / f"{r['id']}{suffix}").unlink(missing_ok=True)
    with db.tx() as c:
        n = c.execute(f"DELETE FROM jobs WHERE status IN ({q})", statuses).rowcount
    bus.publish({"type": "changed", "scope": "jobs"})
    return {"deleted": n}


@router.get("/events")
async def events(request: Request):
    sub = bus.subscribe()

    async def stream():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(sub[1].get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            bus.unsubscribe(sub)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
