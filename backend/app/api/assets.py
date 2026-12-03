from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import config, db, settings
from ..services import asset_manager, pipeline, projects

router = APIRouter(prefix="/api", tags=["assets"])

_MIME = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif", "avif": "image/avif",
         "bmp": "image/bmp", "tiff": "image/tiff"}
_IMMUTABLE = {"Cache-Control": "private, max-age=31536000, immutable"}


def _row(asset_id: int) -> dict:
    r = db.row("SELECT * FROM assets WHERE id=?", (asset_id,))
    if not r:
        raise HTTPException(404, "Asset not found")
    return r


@router.get("/assets")
def list_assets(q: str | None = None, project_id: int | None = None, status: str | None = None, format: str | None = None,
                min_width: int | None = None, min_height: int | None = None, tag: str | None = None,
                origin: str | None = None, sort: str = "created", order: str = "desc", limit: int = 60, offset: int = 0,
                ids: str | None = None):
    id_list = [int(i) for i in ids.split(",") if i.strip().isdigit()] if ids else None
    return asset_manager.list_assets(q=q, project_id=project_id, status=status, fmt=format, min_width=min_width,
                                     min_height=min_height, tag=tag, origin=origin, sort=sort, order=order,
                                     limit=limit, offset=offset, ids=id_list)


@router.get("/tags")
def tags():
    return asset_manager.all_tags()


@router.get("/assets/{asset_id}")
def get_asset(asset_id: int):
    return asset_manager.view(_row(asset_id))


def _file(rel_path: str | None, what: str, media_type: str | None = None, name: str | None = None, download: bool = False):
    p = config.resolve(rel_path)
    if not p or not p.exists():
        raise HTTPException(404, f"The {what} file is missing")
    if download:
        return FileResponse(p, media_type=media_type, filename=name)
    return FileResponse(p, media_type=media_type, headers=_IMMUTABLE)


@router.get("/assets/{asset_id}/original")
def original(asset_id: int, download: bool = False):
    a = _row(asset_id)
    return _file(a["original_path"], "original", _MIME.get(a["file_format"] or ""), f"{a['name']}.{a['file_format']}", download)


@router.get("/assets/{asset_id}/processed")
def processed(asset_id: int, download: bool = False, v: str | None = None):
    a = _row(asset_id)
    if not a["processed_path"]:
        raise HTTPException(404, "This asset has not been processed yet")
    return _file(a["processed_path"], "processed", "image/png", f"{a['name']}.png", download)


@router.get("/assets/{asset_id}/thumb")
def thumb(asset_id: int):
    return _file(_row(asset_id)["thumb_path"], "thumbnail", "image/webp")


@router.get("/assets/{asset_id}/processed-thumb")
def processed_thumb(asset_id: int, v: str | None = None):
    return _file(_row(asset_id)["processed_thumb_path"], "thumbnail", "image/webp")


class AssetPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    tags: list[str] | None = None


@router.patch("/assets/{asset_id}")
def patch_asset(asset_id: int, body: AssetPatch):
    _row(asset_id)
    if body.name is not None:
        n = asset_manager.slugify(body.name)
        db.update("assets", asset_id, name=n)
    if body.tags is not None:
        asset_manager.set_tags(asset_id, body.tags)
    return asset_manager.get(asset_id)


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: int, confirm: bool = False):
    if not confirm:
        raise HTTPException(400, "Deleting requires confirm=true")
    _row(asset_id)
    asset_manager.delete_assets([asset_id])
    return {"deleted": 1}


class BatchDelete(BaseModel):
    ids: list[int] = Field(min_length=1)
    confirm: bool = False


@router.post("/assets/delete")
def delete_many(body: BatchDelete):
    if not body.confirm:
        raise HTTPException(400, "Deleting requires confirm=true")
    return {"deleted": asset_manager.delete_assets(body.ids)}


@router.post("/assets/import")
def import_files(files: list[UploadFile] = File(...), project_id: int | None = Form(default=None),
                 remove_background: bool = Form(default=False)):
    pid = project_id or projects.ensure_default()
    if not projects.get(pid):
        raise HTTPException(404, "Project not found")
    limit = settings.get("extraction.max_image_mb") * 1024 * 1024
    created: list[dict] = []
    errors: list[dict] = []
    duplicates = 0
    for f in files:
        name = f.filename or "image"
        try:
            data = f.file.read(limit + 1)
            if len(data) > limit:
                raise asset_manager.AssetError(f"Larger than the {limit // (1024 * 1024)} MB limit")
            asset, dup = asset_manager.create_asset(pid, data, name=Path(name).name, origin="import")
            duplicates += dup
            created.append(asset_manager.view(asset))
        except asset_manager.AssetError as e:
            errors.append({"name": name, "message": str(e)})
    job_id = None
    if remove_background and created:
        job_id = pipeline.submit_background_removal([a["id"] for a in created], pid)
    pipeline._changed("assets")
    return {"assets": created, "errors": errors, "duplicates": duplicates, "job_id": job_id}


class ExportRequest(BaseModel):
    asset_ids: list[int] = Field(min_length=1)
    kind: str = "processed"


@router.post("/assets/export")
def export(body: ExportRequest):
    try:
        path = asset_manager.export_zip(body.asset_ids, body.kind)
    except asset_manager.AssetError as e:
        raise HTTPException(400, str(e))
    return FileResponse(path, media_type="application/zip", filename=path.name)
