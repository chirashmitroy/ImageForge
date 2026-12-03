from __future__ import annotations

import os
import platform
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import config, db, settings
from ..services import asset_manager
from ..services import background_removal as bgr
from ..services.job_manager import serialize

router = APIRouter(prefix="/api", tags=["system"])

_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def _cached(key: str, ttl: float, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


def gpu_info() -> dict | None:
    def query():
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode != 0 or not out.stdout.strip():
                return None
            name, total, used, driver = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
            return {"name": name, "vram_total_mb": int(total), "vram_used_mb": int(used), "driver": driver}
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    return _cached("gpu", 10, query)


def build_status() -> dict:
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")}
    model = bgr.manager.status()
    return {
        "app": config.APP_NAME, "version": config.APP_VERSION, "python": platform.python_version(),
        "platform": platform.platform(), "data_dir": str(config.DATA_DIR), "models_dir": str(config.MODELS_DIR),
        "gpu": gpu_info(), "model": model,
        "cuda_ready": "CUDAExecutionProvider" in model["available_providers"],
        "storage": _cached("storage", 15, asset_manager.storage_usage),
        "counts": {"projects": db.scalar("SELECT COUNT(*) FROM projects"), "assets": db.scalar("SELECT COUNT(*) FROM assets"),
                   "processed": db.scalar("SELECT COUNT(*) FROM assets WHERE processing_status='done'"),
                   "videos": db.scalar("SELECT COUNT(*) FROM videos")},
        "jobs": {s: counts.get(s, 0) for s in ("queued", "running", "completed", "failed", "cancelled")},
        "internet_note": "Page scanning and image downloading use the internet. Background removal runs fully offline on this computer.",
    }


@router.get("/system/status")
def status():
    return build_status()


@router.get("/dashboard")
def dashboard():
    from ..services import projects
    recent = lambda where: [asset_manager.view(r) for r in db.rows(  # noqa: E731
        f"SELECT * FROM assets WHERE {where} ORDER BY created_at DESC LIMIT 8")]
    processed = [asset_manager.view(r) for r in db.rows(
        "SELECT * FROM assets WHERE processing_status='done' ORDER BY processed_at DESC LIMIT 8")]
    return {
        "status": build_status(),
        "projects": projects.list_all()[:6],
        "recent_extracted": recent("origin='web'"),
        "recent_processed": processed,
        "recent_jobs": [serialize(r) for r in db.rows("SELECT * FROM jobs ORDER BY id DESC LIMIT 8")],
        "failed_jobs": [serialize(r) for r in db.rows(
            "SELECT * FROM jobs WHERE status='failed' OR (status='completed' AND failed_items>0) ORDER BY id DESC LIMIT 5")],
    }


class OpenFolder(BaseModel):
    which: str


@router.post("/system/open-folder")
def open_folder(body: OpenFolder):
    """Open one of the application folders in the OS file manager (whitelisted names only)."""
    path = config.OPENABLE_DIRS.get(body.which)
    if path is None:
        raise HTTPException(400, "Unknown folder")
    path.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))                                      # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return {"opened": str(path)}
    except OSError:
        raise HTTPException(501, f"Could not open the folder automatically. It is located at: {path}")


@router.post("/system/clear-cache")
def clear_cache():
    return {"removed": asset_manager.clear_cache()}


# ------------------------------------------------------------------ settings
class SettingsPatch(BaseModel):
    values: dict


@router.get("/settings")
def get_settings():
    return {"schema": settings.SCHEMA, "groups": [{"id": g, "label": l} for g, l in settings.GROUPS],
            "values": settings.all_values()}


@router.patch("/settings")
def patch_settings(body: SettingsPatch):
    try:
        values = settings.update(body.values)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"values": values}


@router.post("/settings/reset")
def reset_settings():
    return {"values": settings.reset()}
