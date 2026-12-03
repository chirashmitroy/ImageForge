from __future__ import annotations

import logging
import subprocess
import sys
import uuid
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import config, db, safenet, settings
from ..services import asset_manager, projects as project_service, video, video_discovery, video_tools
from ..services.video_tools import VideoError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/videos", tags=["videos"])
_IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
_MIME = {"mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "mkv": "video/x-matroska",
         "ogv": "video/ogg", "avi": "video/x-msvideo"}


class ProbeRequest(BaseModel):
    url: str = Field(min_length=3, max_length=2000)
    deep: bool = False


@router.get("/capabilities")
def capabilities():
    return video_tools.capabilities()


@router.post("/probe")
def probe(req: ProbeRequest):
    url = safenet.normalize_input_url(req.url)
    if not url:
        raise HTTPException(422, "That does not look like a web address")
    try:
        return video_discovery.probe(url, deep=req.deep)
    except safenet.FetchError as e:
        raise HTTPException(502, str(e))


@router.get("/thumb-proxy")
def thumb_proxy(url: str):
    """Fetch a remote preview image for the UI (many sites block hotlinking from other origins)."""
    try:
        r, _ = safenet.open_url(url, referer=url, accept="image/*")
        with closing(r):
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not ctype.startswith("image/"):
                raise HTTPException(415, "Not an image")
            data = safenet.read_limited(r, 4 * 1024 * 1024)
    except safenet.FetchError as e:
        raise HTTPException(502, str(e))
    return Response(data, media_type=ctype, headers={"Cache-Control": "public, max-age=3600"})


class DownloadItem(BaseModel):
    id: str = Field(max_length=40)
    kind: str = Field(max_length=10)
    url: str = Field(max_length=4000)
    page_url: str | None = None
    referer: str | None = None
    title: str | None = Field(default=None, max_length=400)
    extractor: str | None = None
    audio_only: bool = False
    live: bool = False


class DownloadRequest(BaseModel):
    items: list[DownloadItem] = Field(min_length=1, max_length=100)
    project_id: int | None = None
    quality: str | None = None
    remove_background: bool = False
    bg_options: dict | None = None


def _project(project_id: int | None) -> int:
    pid = project_id or project_service.ensure_default()
    if not project_service.get(pid):
        raise HTTPException(404, "Project not found")
    return pid


@router.post("/download")
def download(req: DownloadRequest):
    from ..services.job_manager import manager
    video_tools.ffmpeg_exe()                                   # fail early with a clear message
    quality = req.quality or settings.get("video.quality")
    if quality != "best" and not quality.isdigit():
        raise HTTPException(422, "Invalid quality")
    for it in req.items:
        try:
            safenet.validate_url(it.url)
        except safenet.FetchError as e:
            raise HTTPException(422, f"{it.title or it.url}: {e}")
    if req.remove_background:
        video.resolve_options(req.bg_options)
    items = [i.model_dump() for i in req.items]
    seen, unique = set(), []
    for i in items:
        if i["id"] not in seen:
            seen.add(i["id"])
            unique.append(i)
    pid = _project(req.project_id)
    title = f"Download {len(unique)} video" + ("s" if len(unique) > 1 else "")
    jid = manager.submit("video_download", {"items": unique, "quality": quality, "remove_background": req.remove_background,
                                            "bg_options": req.bg_options or {}}, project_id=pid, title=title, total=len(unique))
    return {"job_id": jid}


class BgRequest(BaseModel):
    video_ids: list[int] = Field(min_length=1, max_length=200)
    project_id: int | None = None
    options: dict | None = None


@router.post("/remove-background")
def remove_background(req: BgRequest):
    return {"job_id": video.submit_video_bg(req.video_ids, req.options or {}, req.project_id)}


@router.get("")
def list_videos(q: str | None = None, project_id: int | None = None, status: str | None = None, sort: str = "created",
                limit: int = 500):
    return video.list_videos(project_id, q, status, sort, limit)


def _row(video_id: int) -> dict:
    r = video.get(video_id)
    if not r:
        raise HTTPException(404, "Video not found")
    return r


@router.get("/{video_id}")
def get_video(video_id: int):
    return video.view(_row(video_id))


def _file(rel_path: str | None, what: str, media_type: str | None, name: str | None = None, download: bool = False,
          immutable: bool = False):
    p = config.resolve(rel_path)
    if not p or not p.is_file():
        raise HTTPException(404, f"The {what} file is missing")
    if download:
        return FileResponse(p, media_type=media_type, filename=name)
    return FileResponse(p, media_type=media_type, headers=_IMMUTABLE if immutable else None)


@router.get("/{video_id}/original")
def original(video_id: int, download: bool = False):
    r = _row(video_id)
    ext = r["file_format"] or "mp4"
    return _file(r["original_path"], "original", _MIME.get(ext, "application/octet-stream"), f"{r['name']}.{ext}", download)


@router.get("/{video_id}/processed")
def processed(video_id: int, download: bool = False, v: str | None = None):
    r = _row(video_id)
    p = r["processed_path"] or ""
    ext = Path(p).suffix.lstrip(".").lower() or "webm"
    return _file(p, "processed", _MIME.get(ext, "application/octet-stream"), f"{r['name']}_nobg.{ext}", download)


@router.get("/{video_id}/thumb")
def thumb(video_id: int):
    return _file(_row(video_id)["thumb_path"], "thumbnail", "image/webp", immutable=True)


@router.get("/{video_id}/processed-thumb")
def processed_thumb(video_id: int, v: str | None = None):
    return _file(_row(video_id)["processed_thumb_path"], "thumbnail", "image/webp")


class VideoPatch(BaseModel):
    name: str = Field(min_length=1, max_length=200)


@router.patch("/{video_id}")
def patch_video(video_id: int, body: VideoPatch):
    _row(video_id)
    return video.rename(video_id, body.name)


@router.delete("/{video_id}")
def delete_video(video_id: int, confirm: bool = False):
    if not confirm:
        raise HTTPException(400, "Deleting requires confirm=true")
    _row(video_id)
    return {"deleted": video.delete_videos([video_id])}


class BatchDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    confirm: bool = False


@router.post("/delete")
def delete_many(body: BatchDelete):
    if not body.confirm:
        raise HTTPException(400, "Deleting requires confirm=true")
    return {"deleted": video.delete_videos(body.ids)}


@router.post("/import")
def import_video(file: UploadFile = File(...), project_id: int | None = Form(default=None)):
    """Add a video file from your computer (for background removal or to keep in the library)."""
    pid = _project(project_id)
    name = file.filename or "video.mp4"
    ext = Path(name).suffix.lower()
    if ext not in video.VIDEO_EXTS:
        raise HTTPException(415, f"Unsupported video type '{ext or 'unknown'}'")
    limit = settings.get("video.max_file_mb") * 1024 * 1024
    config.VIDEO_TMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.VIDEO_TMP_DIR / f"upload_{uuid.uuid4().hex}{ext}"
    size = 0
    try:
        with open(tmp, "wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"File is larger than the {limit // 1048576} MB limit (Settings > Video)")
                out.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        return video.import_file(tmp, name, pid)
    except VideoError:
        tmp.unlink(missing_ok=True)
        raise


@router.post("/update-downloader")
def update_downloader():
    """Download engines break when sites change; this upgrades yt-dlp in place (restart the app afterwards)."""
    try:
        import yt_dlp
        before = yt_dlp.version.__version__
    except ImportError:
        before = None
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"], capture_output=True, text=True,
                           timeout=240, **video_tools.popen_kwargs())
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "The update timed out")
    if r.returncode != 0:
        raise HTTPException(502, "Update failed: " + (r.stderr or r.stdout)[-300:])
    after = subprocess.run([sys.executable, "-c", "import yt_dlp;print(yt_dlp.version.__version__)"], capture_output=True,
                           text=True, timeout=30, **video_tools.popen_kwargs()).stdout.strip() or None
    return {"before": before, "after": after, "restart_required": before != after}
