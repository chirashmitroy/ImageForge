from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import settings
from ..services import background_removal as bgr
from ..services import pipeline
from ..services.job_manager import manager, serialize
from .. import db

router = APIRouter(prefix="/api/processing", tags=["processing"])


class BgRequest(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=2000)
    project_id: int | None = None


@router.post("/background-removal")
def start(req: BgRequest):
    return {"job_id": pipeline.submit_background_removal(req.asset_ids, req.project_id)}


def _job(job_id: int) -> dict:
    row = db.row("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        raise HTTPException(404, "Job not found")
    return row


@router.get("/jobs/{job_id}")
def job(job_id: int):
    return serialize(_job(job_id), detail=True)


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: int):
    _job(job_id)
    return serialize(manager.cancel(job_id))


@router.post("/jobs/{job_id}/retry")
def retry(job_id: int):
    _job(job_id)
    try:
        return serialize(manager.retry(job_id))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/model")
def model_status():
    return {**bgr.manager.status(), "engine_setting": settings.get("ai.engine"), "provider_setting": settings.get("gpu.provider")}


@router.post("/model/load")
def model_load():
    try:
        bgr.manager.ensure_loaded()
    except bgr.ModelError as e:
        raise HTTPException(400, str(e))
    return bgr.manager.status()


@router.post("/model/unload")
def model_unload():
    bgr.manager.unload()
    return bgr.manager.status()
