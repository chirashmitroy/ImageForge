"""Job handlers: scan -> download -> background removal. Registered with the job manager at startup."""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .. import config, db, safenet, settings
from . import asset_manager, background_removal as bgr, downloader, image_discovery, resolution_selector
from .job_manager import JobCancelled, JobContext, bus, manager

log = logging.getLogger(__name__)


def _changed(scope: str) -> None:
    bus.publish({"type": "changed", "scope": scope})


# ----------------------------------------------------------------------------- scan
def _scan_one(ctx: JobContext, url: str) -> int | None:
    """Scan a page. Returns the candidate id of the best candidate (or None)."""
    ctx.check_cancel()
    db.run("DELETE FROM scans WHERE job_id=? AND page_url=?", (ctx.id, url))     # retry replaces earlier attempt
    scan_id = db.run("INSERT INTO scans(job_id,project_id,page_url,status,created_at) VALUES(?,?,?,?,?)",
                     (ctx.id, ctx.project_id, url, "running", db.now()))
    ctx.current(url)
    try:
        page = image_discovery.fetch_page(url)
        raws = image_discovery.build_candidates(page)
        if not raws:
            raise safenet.FetchError("No images were found on this page (it may need JavaScript rendering: Settings > Extraction)")
        ranked = resolution_selector.probe_and_rank(raws, page.final_url, should_stop=ctx.cancelled)
        ctx.check_cancel()
        best = resolution_selector.best_index(ranked)
        ids: list[int] = []
        best_id = None
        with db.tx():
            for i, r in enumerate(ranked):
                p, raw = r.probe, r.raw
                cid = db.run(
                    "INSERT INTO candidates(scan_id,image_url,page_url,source_type,method,width,height,file_format,file_size,"
                    "score,reasons,rank,status,error_message,selected,head_hash,dup_of,upgraded_from,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (scan_id, raw.url, page.final_url, raw.source_type, raw.method, p.width, p.height,
                     resolution_selector.FORMAT_EXT.get((p.fmt or "").upper(), (p.fmt or "").lower() or None), p.size,
                     r.score, json.dumps(r.reasons), i + 1, "ok" if p.ok else "failed", p.error,
                     1 if i == best else 0, p.head_hash, ids[r.dup_of] if r.dup_of is not None else None,
                     raw.upgraded_from, db.now()))
                ids.append(cid)
                if i == best:
                    best_id = cid
        for cid, r in zip(ids, ranked):
            if r.probe.body:
                downloader.write_cache(cid, r.probe.body)
        if best is None:
            msg = (f"Found {len(raws)} image URL(s) but none could be downloaded. The site may block hotlinking, "
                   "require a login, or load images with JavaScript.")
            db.update("scans", scan_id, status="failed", error_message=msg, final_url=page.final_url,
                      page_title=page.title, adapters=",".join(page.adapters))
            raise safenet.FetchError(msg)
        db.update("scans", scan_id, status="done", final_url=page.final_url, page_title=page.title,
                  adapters=",".join(page.adapters))
        return best_id
    except JobCancelled:
        db.update("scans", scan_id, status="failed", error_message="Cancelled")
        raise
    except safenet.FetchError as e:
        db.run("UPDATE scans SET status='failed', error_message=COALESCE(error_message, ?) WHERE id=?", (str(e), scan_id))
        raise
    except Exception as e:
        log.exception("Scan of %s failed", url)
        db.update("scans", scan_id, status="failed", error_message=f"Unexpected error: {type(e).__name__}: {e}")
        raise


def handle_scan(ctx: JobContext) -> None:
    urls: list[str] = ctx.payload["urls"]
    quick = ctx.payload.get("mode") == "quick"
    ctx.set_total(len(urls))
    done = set(ctx.result.get("done", []))
    todo = [u for u in urls if u not in done]
    cancelled = False

    def work(url: str) -> int | None:
        best = _scan_one(ctx, url)
        if quick and best:
            asset, _ = downloader.download_candidate(best, ctx.project_id)
            ctx.item_done(url, asset["id"])
            _changed("assets")
        else:
            ctx.item_done(url)
        return best

    with ThreadPoolExecutor(max_workers=settings.get("extraction.page_concurrency"), thread_name_prefix="scan") as pool:
        futures = {pool.submit(work, u): u for u in todo}
        for f in as_completed(futures):
            try:
                f.result()
            except JobCancelled:
                cancelled = True
            except Exception as e:
                ctx.item_failed(futures[f], str(e) or type(e).__name__)
    if cancelled:
        raise JobCancelled()
    ctx.result["output_dir"] = "originals"
    assets = ctx.result.get("assets", [])
    if quick and assets and ctx.payload.get("remove_background"):
        submit_background_removal(assets, ctx.project_id)


# ----------------------------------------------------------------------------- download
def handle_download(ctx: JobContext) -> None:
    ids: list[int] = ctx.payload["candidate_ids"]
    ctx.set_total(len(ids))
    done = set(ctx.result.get("done", []))
    todo = [c for c in ids if str(c) not in done]
    cancelled = False

    def work(cid: int) -> None:
        ctx.check_cancel()
        asset, _ = downloader.download_candidate(cid, ctx.project_id)
        ctx.item_done(str(cid), asset["id"])

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="dl") as pool:
        futures = {pool.submit(work, c): c for c in todo}
        for f in as_completed(futures):
            try:
                f.result()
            except JobCancelled:
                cancelled = True
            except Exception as e:
                ctx.item_failed(str(futures[f]), str(e) or type(e).__name__)
    _changed("assets")
    if cancelled:
        raise JobCancelled()
    ctx.result["output_dir"] = "originals"
    if ctx.payload.get("remove_background") and ctx.result.get("assets"):
        submit_background_removal(ctx.result["assets"], ctx.project_id)


# ----------------------------------------------------------------------------- background removal
def processed_path(asset: dict) -> Path:
    return config.PROCESSED_DIR / str(asset["project_id"]) / f"{asset['id']}_{asset['name']}.png"


def submit_background_removal(asset_ids: list[int], project_id: int | None) -> int:
    ids = [i for i in dict.fromkeys(asset_ids)]
    if not ids:
        raise asset_manager.AssetError("No images selected")
    q = ",".join("?" * len(ids))
    found = db.rows(f"SELECT id, project_id FROM assets WHERE id IN ({q})", ids)
    if len(found) != len(ids):
        raise asset_manager.AssetError("Some of the selected images no longer exist")
    with db.tx() as c:
        c.execute(f"UPDATE assets SET processing_status='queued', error_message=NULL WHERE id IN ({q})", ids)
    _changed("assets")
    title = "Remove background" + (f" ({len(ids)} images)" if len(ids) > 1 else "")
    return manager.submit("background_removal", {"asset_ids": ids}, project_id=project_id or found[0]["project_id"],
                          title=title, total=len(ids))


def _reset_pending(ids: list[int]) -> None:
    for aid in ids:
        db.run("UPDATE assets SET processing_status=CASE WHEN processed_path IS NULL THEN 'none' ELSE 'done' END "
               "WHERE id=? AND processing_status IN ('queued','processing')", (aid,))


def handle_background_removal(ctx: JobContext) -> None:
    ids: list[int] = ctx.payload["asset_ids"]
    done = set(ctx.result.get("done", []))
    todo = [i for i in ids if str(i) not in done]
    ctx.set_total(len(ids))
    ctx.result["output_dir"] = "processed"
    ctx.current("Loading model...")
    for aid in todo:                       # (re)mark so retries show as queued again
        db.run("UPDATE assets SET processing_status='queued' WHERE id=?", (aid,))
    try:
        bgr.manager.ensure_loaded()
    except Exception as e:
        msg = str(e) or type(e).__name__
        if not isinstance(e, bgr.ModelError):
            log.exception("Model load failed")
        for aid in todo:
            db.update("assets", aid, processing_status="failed", error_message=msg)
            ctx.item_failed(str(aid), msg)
        _changed("assets")
        return
    try:
        for aid in todo:
            ctx.check_cancel()
            a = db.row("SELECT * FROM assets WHERE id=?", (aid,))
            if not a or not a["original_path"]:
                ctx.item_failed(str(aid), "The image was deleted")
                continue
            ctx.current(f"{a['name']} ({ctx.done + ctx.failed + 1}/{ctx.total})")
            db.update("assets", aid, processing_status="processing", error_message=None)
            _changed("assets")
            try:
                src = config.resolve(a["original_path"])
                dst = processed_path(a)
                res = bgr.process_file(src, dst)
                thumb = config.THUMBS_DIR / f"{aid}_p.webp"
                asset_manager.make_thumbnail(dst, thumb)
                db.update("assets", aid, processing_status="done", processed_path=config.rel(dst),
                          processed_thumb_path=config.rel(thumb), model_name=res["model"], provider=res["provider"],
                          processing_ms=res["ms"], processed_at=db.now(), error_message=res["note"])
                ctx.item_done(str(aid), aid)
            except Exception as e:
                msg = str(e) or type(e).__name__
                if not isinstance(e, (bgr.ModelError, asset_manager.AssetError)):
                    log.exception("Background removal failed for asset %s", aid)
                    msg = f"Unexpected error: {type(e).__name__}: {msg}"
                db.update("assets", aid, processing_status="failed", error_message=msg)
                ctx.item_failed(str(aid), msg)
            _changed("assets")
    except JobCancelled:
        _reset_pending(todo)
        _changed("assets")
        raise


def register() -> None:
    manager.register("scan", "io", handle_scan)
    manager.register("download", "io", handle_download)
    manager.register("background_removal", "gpu", handle_background_removal)
