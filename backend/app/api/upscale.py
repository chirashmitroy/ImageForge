from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..services import upscaler

router = APIRouter(prefix="/api/upscale", tags=["upscale"])


class UpscaleOptions(BaseModel):
    method: str = "ai"
    model: str | None = None
    scale: float | None = None
    target: int | None = None
    sharpen: int = 60
    format: str | None = None


class ImagesRequest(BaseModel):
    asset_ids: list[int] = Field(min_length=1, max_length=500)
    options: UpscaleOptions = UpscaleOptions()
    project_id: int | None = None


class VideosRequest(BaseModel):
    video_ids: list[int] = Field(min_length=1, max_length=50)
    options: UpscaleOptions = UpscaleOptions()
    project_id: int | None = None


@router.get("/status")
def status():
    return upscaler.engine.status()


@router.post("/images")
def images(req: ImagesRequest):
    return {"job_id": upscaler.submit_images(req.asset_ids, req.options.model_dump(), req.project_id)}


@router.post("/videos")
def videos(req: VideosRequest):
    return {"job_id": upscaler.submit_videos(req.video_ids, req.options.model_dump(), req.project_id)}