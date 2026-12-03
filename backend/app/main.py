"""ImageForge Studio - FastAPI application (API + built frontend on one local port)."""
from __future__ import annotations

import logging
import logging.handlers
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, safenet, settings
from .api import assets, extraction, jobs, processing, projects, system, upscale as upscale_api, video as video_api
from .services import asset_manager, pipeline
from .services import upscaler, video as video_service
from .services.upscaler import UpscaleError
from .services.video_tools import VideoError
from .services import background_removal as bgr
from .services import projects as project_service
from .services.job_manager import manager

log = logging.getLogger("imageforge")


def setup_logging() -> None:
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if any(getattr(h, "_imageforge", False) for h in root.handlers):
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(config.LOGS_DIR / "imageforge.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    sh = logging.StreamHandler()
    for h in (fh, sh):
        h.setFormatter(fmt)
        h._imageforge = True        # type: ignore[attr-defined]
        root.addHandler(h)
    root.setLevel(settings.get("advanced.log_level"))
    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.migrate()
    setup_logging()
    project_service.ensure_default()
    pipeline.register()
    video_service.register()
    upscaler.register()
    manager.start()
    threading.Thread(target=asset_manager.trim_cache, daemon=True).start()
    if settings.get("ai.preload"):
        def preload():
            try:
                bgr.manager.ensure_loaded()
            except Exception as e:
                log.warning("Model preload failed: %s", e)
        threading.Thread(target=preload, daemon=True, name="preload").start()
    log.info("%s %s ready. Data folder: %s", config.APP_NAME, config.APP_VERSION, config.DATA_DIR)
    yield


app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION, lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


class LocalOnlyMiddleware:
    """Defends the local API against other websites: DNS-rebinding (Host check) and cross-site writes (Origin check)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope["headers"]}
            host = headers.get("host", "")
            host = host[: host.index("]") + 1] if host.startswith("[") else host.split(":")[0]
            bad = host not in config.ALLOWED_HOSTS
            if not bad and scope["method"] not in ("GET", "HEAD", "OPTIONS"):
                origin = headers.get("origin")
                bad = (origin is not None and origin not in config.ALLOWED_ORIGINS) or \
                      (origin is None and headers.get("sec-fetch-site") == "cross-site")
            if bad:
                await PlainTextResponse("Forbidden", status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(LocalOnlyMiddleware)


@app.exception_handler(asset_manager.AssetError)
async def _asset_error(_: Request, e: asset_manager.AssetError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(safenet.FetchError)
async def _fetch_error(_: Request, e: safenet.FetchError):
    return JSONResponse({"detail": str(e)}, status_code=502)


@app.exception_handler(bgr.ModelError)
async def _model_error(_: Request, e: bgr.ModelError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(VideoError)
async def _video_error(_: Request, e: VideoError):
    return JSONResponse({"detail": str(e)}, status_code=400)

@app.exception_handler(UpscaleError)
async def _upscale_error(_: Request, e: UpscaleError):
    return JSONResponse({"detail": str(e)}, status_code=400)

for r in (system.router, extraction.router, processing.router, assets.router, projects.router, jobs.router, video_api.router, upscale_api.router):
    app.include_router(r)

# ---- built frontend (frontend/dist), served from the same origin so no CORS is needed
_dist = config.FRONTEND_DIST
if (_dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(404, "Not found")
    if not (_dist / "index.html").exists():
        return JSONResponse({"detail": "The web interface (frontend\\dist) is missing. Extract the whole zip again, or run REPAIR.bat."},
                            status_code=503)
    target = (_dist / full_path).resolve()
    if full_path and target.is_file() and _dist.resolve() in target.parents:
        return FileResponse(target)
    return FileResponse(_dist / "index.html", headers={"Cache-Control": "no-cache"})
