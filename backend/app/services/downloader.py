"""Download chosen candidates into the project as untouched originals (plus preview-cache helpers)."""
from __future__ import annotations

import os
import posixpath
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlparse

from .. import config, db, safenet, settings
from . import asset_manager


def cache_path(candidate_id: int) -> Path:
    return config.CANDIDATE_CACHE_DIR / f"{candidate_id}.bin"


def write_cache(candidate_id: int, data: bytes) -> None:
    p = cache_path(candidate_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _candidate(cid: int) -> dict:
    c = db.row("SELECT c.*, s.project_id AS scan_project, s.page_title FROM candidates c "
               "JOIN scans s ON s.id=c.scan_id WHERE c.id=?", (cid,))
    if not c:
        raise asset_manager.AssetError(f"Candidate {cid} no longer exists (its scan was cleared)")
    return c


def ensure_cached(cid: int) -> Path:
    """Local copy of the full candidate file, downloading it only when we don't already have it."""
    p = cache_path(cid)
    if p.exists() and p.stat().st_size > 0:
        return p
    c = _candidate(cid)
    try:
        r, _ = safenet.open_url(c["image_url"], referer=c["page_url"], accept="image/avif,image/webp,image/*,*/*;q=0.8")
        with closing(r):
            data = safenet.read_limited(r, settings.get("extraction.max_image_mb") * 1024 * 1024)
    except safenet.FetchError as e:
        raise asset_manager.AssetError(str(e)) from e
    write_cache(cid, data)
    return p


def preview_thumb(cid: int) -> Path:
    thumb = config.CANDIDATE_CACHE_DIR / f"{cid}.thumb.webp"
    if not thumb.exists():
        asset_manager.make_thumbnail(ensure_cached(cid), thumb, 480)
    return thumb


def _name_for(c: dict) -> str:
    stem = Path(unquote(posixpath.basename(urlparse(c["image_url"]).path))).stem
    if not stem or len(stem) < 3 or stem.isdigit():
        stem = c.get("page_title") or stem or "image"
    return stem


def download_candidate(cid: int, project_id: int | None = None) -> tuple[dict, bool]:
    """Returns (asset row, duplicate). Idempotent: a candidate already downloaded returns its asset."""
    c = _candidate(cid)
    if c["asset_id"]:
        existing = db.row("SELECT * FROM assets WHERE id=?", (c["asset_id"],))
        if existing:
            return existing, True
    project_id = project_id or c["scan_project"]
    if not project_id or not db.scalar("SELECT 1 FROM projects WHERE id=?", (project_id,)):
        raise asset_manager.AssetError("Choose a project to save into")
    t0 = time.perf_counter()
    data = ensure_cached(cid).read_bytes()
    ms = int((time.perf_counter() - t0) * 1000)
    try:
        asset, dup = asset_manager.create_asset(
            project_id, data, name=_name_for(c), origin="web", source_page_url=c["page_url"],
            source_image_url=c["image_url"], download_ms=ms)
    except asset_manager.AssetError as e:
        db.update("candidates", cid, status="failed", error_message=str(e))
        raise
    db.update("candidates", cid, status="downloaded", asset_id=asset["id"])
    return asset, dup
