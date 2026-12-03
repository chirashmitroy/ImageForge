"""Project CRUD."""
from __future__ import annotations

from .. import db
from . import asset_manager

DEFAULT_NAME = "My First Project"


def ensure_default() -> int:
    pid = db.scalar("SELECT id FROM projects ORDER BY id LIMIT 1")
    if pid:
        return pid
    return create(DEFAULT_NAME, "Created automatically")["id"]


def create(name: str, description: str = "") -> dict:
    name = name.strip()
    if not name:
        raise asset_manager.AssetError("Project name cannot be empty")
    pid = db.run("INSERT INTO projects(name,description,created_at,updated_at) VALUES(?,?,?,?)",
                 (name[:120], description.strip()[:1000], db.now(), db.now()))
    return get(pid)


def get(pid: int) -> dict | None:
    return db.row(_SELECT + " WHERE p.id=?", (pid,))


def list_all() -> list[dict]:
    return db.rows(_SELECT + " ORDER BY p.updated_at DESC")


_SELECT = """SELECT p.*,
  (SELECT COUNT(*) FROM assets a WHERE a.project_id=p.id) AS asset_count,
  (SELECT COUNT(*) FROM assets a WHERE a.project_id=p.id AND a.processing_status='done') AS processed_count,
  (SELECT a.id FROM assets a WHERE a.project_id=p.id ORDER BY a.created_at DESC LIMIT 1) AS cover_asset_id
  FROM projects p"""


def urls(pid: int) -> list[dict]:
    return db.rows("SELECT source_page_url AS url, COUNT(*) AS assets FROM assets WHERE project_id=? "
                   "AND source_page_url IS NOT NULL GROUP BY source_page_url ORDER BY MAX(created_at) DESC", (pid,))


def update(pid: int, name: str | None, description: str | None) -> dict | None:
    if not get(pid):
        return None
    fields: dict = {"updated_at": db.now()}
    if name is not None:
        if not name.strip():
            raise asset_manager.AssetError("Project name cannot be empty")
        fields["name"] = name.strip()[:120]
    if description is not None:
        fields["description"] = description.strip()[:1000]
    db.update("projects", pid, **fields)
    return get(pid)


def delete(pid: int) -> bool:
    if not get(pid):
        return False
    ids = [r["id"] for r in db.rows("SELECT id FROM assets WHERE project_id=?", (pid,))]
    asset_manager.delete_assets(ids)
    from . import video
    video.delete_videos([r["id"] for r in db.rows("SELECT id FROM videos WHERE project_id=?", (pid,))])
    db.run("DELETE FROM projects WHERE id=?", (pid,))
    return True
