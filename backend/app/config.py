"""Paths and process-level configuration. User-facing options live in settings.py."""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "ImageForge Studio"
APP_VERSION = "1.0.0"

BASE_DIR = Path(os.environ.get("IMAGEFORGE_HOME") or Path(__file__).resolve().parents[2]).resolve()
DATA_DIR = Path(os.environ.get("IMAGEFORGE_DATA") or BASE_DIR / "data").resolve()
MODELS_DIR = Path(os.environ.get("IMAGEFORGE_MODELS") or BASE_DIR / "models").resolve()
LOGS_DIR = Path(os.environ.get("IMAGEFORGE_LOGS") or BASE_DIR / "logs").resolve()
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"

ORIGINALS_DIR = DATA_DIR / "originals"
PROCESSED_DIR = DATA_DIR / "processed"
THUMBS_DIR = DATA_DIR / "thumbnails"
CACHE_DIR = DATA_DIR / "cache"
CANDIDATE_CACHE_DIR = CACHE_DIR / "candidates"
EXPORTS_DIR = DATA_DIR / "exports"
VIDEOS_DIR = DATA_DIR / "videos"
VIDEO_ORIGINALS_DIR = VIDEOS_DIR / "originals"
VIDEO_PROCESSED_DIR = VIDEOS_DIR / "processed"
VIDEO_TMP_DIR = CACHE_DIR / "video_tmp"
PROJECTS_DIR = DATA_DIR / "projects"
DB_PATH = DATA_DIR / "app.db"

HOST = os.environ.get("IMAGEFORGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("IMAGEFORGE_PORT", "8000"))

# Browser origins allowed to call state-changing endpoints (Vite dev server + the app itself).
ALLOWED_ORIGINS = {
    f"http://localhost:{PORT}",
    f"http://127.0.0.1:{PORT}",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
}
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}

OPENABLE_DIRS = {
    "data": DATA_DIR,
    "originals": ORIGINALS_DIR,
    "processed": PROCESSED_DIR,
    "exports": EXPORTS_DIR,
    "videos": VIDEOS_DIR,
    "models": MODELS_DIR,
    "logs": LOGS_DIR,
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, ORIGINALS_DIR, PROCESSED_DIR, THUMBS_DIR, CANDIDATE_CACHE_DIR,
              EXPORTS_DIR, PROJECTS_DIR, MODELS_DIR, LOGS_DIR, VIDEO_ORIGINALS_DIR, VIDEO_PROCESSED_DIR, VIDEO_TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def rel(path: Path | str) -> str:
    """Path relative to DATA_DIR, with forward slashes (what we store in the DB)."""
    return Path(path).resolve().relative_to(DATA_DIR).as_posix()


def resolve(rel_path: str | None) -> Path | None:
    """Resolve a stored relative path, refusing anything that escapes DATA_DIR."""
    if not rel_path:
        return None
    p = (DATA_DIR / rel_path).resolve()
    if DATA_DIR != p and DATA_DIR not in p.parents:
        raise ValueError("Path escapes the data directory")
    return p
