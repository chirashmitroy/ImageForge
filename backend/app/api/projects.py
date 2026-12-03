from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import db
from ..services import asset_manager, projects

router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


def _get(pid: int) -> dict:
    p = projects.get(pid)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


@router.get("")
def list_projects():
    return projects.list_all()


@router.post("")
def create(body: ProjectCreate):
    return projects.create(body.name, body.description)


@router.get("/{pid}")
def get_project(pid: int):
    return {**_get(pid), "urls": projects.urls(pid)}


@router.patch("/{pid}")
def patch(pid: int, body: ProjectPatch):
    _get(pid)
    return projects.update(pid, body.name, body.description)


@router.delete("/{pid}")
def delete(pid: int, confirm: bool = False):
    if not confirm:
        raise HTTPException(400, "Deleting a project requires confirm=true")
    _get(pid)
    if db.scalar("SELECT COUNT(*) FROM projects") <= 1:
        raise HTTPException(400, "You need at least one project")
    projects.delete(pid)
    return {"deleted": True}


@router.post("/{pid}/export")
def export(pid: int, kind: str = "processed"):
    _get(pid)
    ids = [r["id"] for r in db.rows("SELECT id FROM assets WHERE project_id=?", (pid,))]
    try:
        path = asset_manager.export_zip(ids, kind)
    except asset_manager.AssetError as e:
        raise HTTPException(400, str(e))
    return FileResponse(path, media_type="application/zip", filename=path.name)
