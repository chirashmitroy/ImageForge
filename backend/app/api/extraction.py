from __future__ import annotations

import json
import mimetypes
import re
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import db, safenet, settings
from ..services import asset_manager, downloader, projects
from ..services.job_manager import manager

router = APIRouter(prefix="/api/extraction", tags=["extraction"])


def classify(tokens: list[str]) -> dict:
    valid: list[str] = []
    duplicates: list[str] = []
    invalid: list[dict] = []
    seen: set[str] = set()
    for tok in tokens:
        url = safenet.normalize_input_url(tok)
        if url is None:
            invalid.append({"input": tok, "reason": "Not a valid http(s) URL"})
        elif url in seen:
            duplicates.append(url)
        else:
            seen.add(url)
            valid.append(url)
    return {"valid": valid, "duplicates": duplicates, "invalid": invalid}


def split_text(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        out += [t for t in re.split(r"[\s,]+", line) if t]
    return out


class ValidateRequest(BaseModel):
    text: str = Field(max_length=500_000)


@router.post("/validate")
def validate(req: ValidateRequest):
    """Validate pasted/imported URLs and report duplicates before scanning."""
    return classify(split_text(req.text))


class ScanRequest(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=500)
    project_id: int | None = None
    mode: Literal["select", "quick"] | None = None
    remove_background: bool | None = None


@router.post("/scan")
def start_scan(req: ScanRequest):
    tokens = [t for u in req.urls for t in split_text(u)]
    res = classify(tokens)
    if not res["valid"]:
        raise HTTPException(422, "No valid URLs to scan")
    pid = req.project_id or projects.ensure_default()
    if not projects.get(pid):
        raise HTTPException(404, "Project not found")
    mode = req.mode or settings.get("general.default_mode")
    rm = settings.get("general.auto_remove_bg") if req.remove_background is None else req.remove_background
    n = len(res["valid"])
    jid = manager.submit("scan", {"urls": res["valid"], "mode": mode, "remove_background": rm},
                         project_id=pid, title=f"{'Quick extract' if mode == 'quick' else 'Scan'} {n} page{'s' if n != 1 else ''}", total=n)
    return {"job_id": jid, "accepted": res["valid"], "duplicates": res["duplicates"], "invalid": res["invalid"]}


def _candidate_view(c: dict) -> dict:
    return {
        "id": c["id"], "image_url": c["image_url"], "source_type": c["source_type"], "method": c["method"],
        "width": c["width"], "height": c["height"], "file_format": c["file_format"], "file_size": c["file_size"],
        "score": c["score"], "reasons": json.loads(c["reasons"] or "[]"), "rank": c["rank"], "status": c["status"],
        "error_message": c["error_message"], "selected": bool(c["selected"]), "dup_of": c["dup_of"],
        "upgraded_from": c["upgraded_from"], "asset_id": c["asset_id"],
        "preview_url": f"/api/extraction/candidates/{c['id']}/preview",
        "full_url": f"/api/extraction/candidates/{c['id']}/preview?full=1",
    }


@router.get("/jobs/{job_id}")
def scan_results(job_id: int):
    from ..services.job_manager import serialize
    job = db.row("SELECT * FROM jobs WHERE id=? AND job_type='scan'", (job_id,))
    if not job:
        raise HTTPException(404, "Scan job not found")
    scans = db.rows("SELECT * FROM scans WHERE job_id=? ORDER BY id", (job_id,))
    cands = db.rows("SELECT c.* FROM candidates c JOIN scans s ON s.id=c.scan_id WHERE s.job_id=? ORDER BY c.scan_id, c.rank", (job_id,))
    by_scan: dict[int, list[dict]] = {}
    for c in cands:
        by_scan.setdefault(c["scan_id"], []).append(_candidate_view(c))
    return {"job": serialize(job), "scans": [
        {"id": s["id"], "page_url": s["page_url"], "final_url": s["final_url"], "page_title": s["page_title"],
         "status": s["status"], "error_message": s["error_message"], "adapters": [a for a in s["adapters"].split(",") if a],
         "candidates": by_scan.get(s["id"], [])} for s in scans]}


class SelectRequest(BaseModel):
    candidate_id: int
    selected: bool = True
    exclusive: bool = True        # one image per page by default


@router.post("/select")
def select(req: SelectRequest):
    c = db.row("SELECT id, scan_id, status FROM candidates WHERE id=?", (req.candidate_id,))
    if not c:
        raise HTTPException(404, "Candidate not found")
    if req.selected and c["status"] == "failed":
        raise HTTPException(400, "This candidate could not be downloaded, so it cannot be selected")
    with db.tx() as conn:
        if req.selected and req.exclusive:
            conn.execute("UPDATE candidates SET selected=0 WHERE scan_id=?", (c["scan_id"],))
        conn.execute("UPDATE candidates SET selected=? WHERE id=?", (1 if req.selected else 0, req.candidate_id))
    return {"ok": True}


class DownloadRequest(BaseModel):
    candidate_ids: list[int] | None = None
    job_id: int | None = None             # download every selected candidate of this scan
    project_id: int | None = None
    remove_background: bool | None = None


@router.post("/download")
def download(req: DownloadRequest):
    ids = req.candidate_ids
    if not ids and req.job_id:
        ids = [r["id"] for r in db.rows(
            "SELECT c.id FROM candidates c JOIN scans s ON s.id=c.scan_id WHERE s.job_id=? AND c.selected=1 AND c.status='ok'",
            (req.job_id,))]
    if not ids:
        raise HTTPException(400, "Nothing selected to download")
    q = ",".join("?" * len(ids))
    existing = {r["id"] for r in db.rows(f"SELECT id FROM candidates WHERE id IN ({q})", ids)}
    if existing != set(ids):
        raise HTTPException(404, "Some candidates no longer exist")
    pid = req.project_id
    if not pid and req.job_id:
        pid = db.scalar("SELECT project_id FROM jobs WHERE id=?", (req.job_id,))
    pid = pid or projects.ensure_default()
    if not projects.get(pid):
        raise HTTPException(404, "Project not found")
    rm = settings.get("general.auto_remove_bg") if req.remove_background is None else req.remove_background
    jid = manager.submit("download", {"candidate_ids": ids, "remove_background": rm}, project_id=pid,
                         title=f"Download {len(ids)} image{'s' if len(ids) != 1 else ''}", total=len(ids))
    return {"job_id": jid}


_MIME = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif", "avif": "image/avif",
         "bmp": "image/bmp", "tiff": "image/tiff"}


@router.get("/candidates/{cid}/preview")
def preview(cid: int, full: bool = False):
    c = db.row("SELECT file_format FROM candidates WHERE id=?", (cid,))
    if not c:
        raise HTTPException(404, "Candidate not found")
    try:
        if full:
            path = downloader.ensure_cached(cid)
            mime = _MIME.get((c["file_format"] or "").lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        else:
            path, mime = downloader.preview_thumb(cid), "image/webp"
    except asset_manager.AssetError as e:
        raise HTTPException(502, str(e))
    except Exception:
        raise HTTPException(502, "Preview could not be generated")
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})
