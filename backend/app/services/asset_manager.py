"""Assets on disk and in SQLite: creation, thumbnails, listing, tags, deletion, export."""
from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from .. import config, db, settings

Image.MAX_IMAGE_PIXELS = 200_000_000

FORMAT_EXT = {"JPEG": "jpg", "MPO": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif", "BMP": "bmp", "TIFF": "tiff", "AVIF": "avif"}
SORTS = {"created": "a.created_at", "resolution": "(COALESCE(a.width,0)*COALESCE(a.height,0))",
         "size": "COALESCE(a.file_size,0)", "name": "a.name COLLATE NOCASE"}


class AssetError(Exception):
    """User-presentable asset error."""


def slugify(text: str, maxlen: int = 60) -> str:
    text = re.sub(r"[^\w\-. ]+", "", text or "", flags=re.UNICODE).strip().replace(" ", "-")
    text = re.sub(r"-{2,}", "-", text).strip("-._")
    return (text[:maxlen] or "image")


def oriented_size(im: Image.Image) -> tuple[int, int]:
    return (im.height, im.width) if im.getexif().get(0x0112, 1) in (5, 6, 7, 8) else (im.width, im.height)


def make_thumbnail(src: Path, dst: Path, size: int | None = None) -> None:
    size = size or settings.get("output.thumbnail_size")
    with Image.open(src) as im:
        try:
            im.draft("RGB", (size * 2, size * 2))     # JPEG: decode at reduced scale, much faster
        except Exception:
            pass
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if ("A" in im.mode or "transparency" in im.info) else "RGB")
        im.thumbnail((size, size), Image.LANCZOS)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        im.save(tmp, format="WEBP", quality=82, method=4)
    os.replace(tmp, dst)


def read_image_info(data: bytes) -> tuple[int, int, str]:
    """Validate bytes as an image; returns (width, height, ext). Raises AssetError."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()                                  # must run before any other call on the image
        with Image.open(io.BytesIO(data)) as im:
            fmt = im.format or ""
            w, h = oriented_size(im)
    except Image.DecompressionBombError:
        raise AssetError("Image is too large to process safely") from None
    except Exception:
        raise AssetError("File is not a valid or supported image") from None
    ext = FORMAT_EXT.get(fmt.upper())
    if not ext:
        raise AssetError(f"Unsupported image format: {fmt or 'unknown'}")
    return w, h, ext


def create_asset(project_id: int, data: bytes, *, name: str, origin: str, source_page_url: str | None = None,
                 source_image_url: str | None = None, download_ms: int | None = None) -> tuple[dict, bool]:
    """Store original bytes untouched. Returns (asset_row, duplicate). Duplicates (same SHA-256 in the project) reuse the existing asset."""
    w, h, ext = read_image_info(data)
    sha = hashlib.sha256(data).hexdigest()
    existing = db.row("SELECT * FROM assets WHERE project_id=? AND sha256=?", (project_id, sha))
    if existing:
        return existing, True
    base = slugify(Path(name).stem)
    aid = db.run(
        "INSERT INTO assets(project_id,name,origin,source_page_url,source_image_url,width,height,file_format,file_size,sha256,"
        "download_ms,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (project_id, base, origin, source_page_url, source_image_url, w, h, ext, len(data), sha, download_ms, db.now()))
    try:
        orig = config.ORIGINALS_DIR / str(project_id) / f"{aid}_{base}.{ext}"
        orig.parent.mkdir(parents=True, exist_ok=True)
        tmp = orig.with_name(orig.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, orig)
        thumb = config.THUMBS_DIR / f"{aid}.webp"
        make_thumbnail(orig, thumb)
        db.update("assets", aid, original_path=config.rel(orig), thumb_path=config.rel(thumb))
    except Exception as e:
        db.run("DELETE FROM assets WHERE id=?", (aid,))
        for p in (config.ORIGINALS_DIR / str(project_id)).glob(f"{aid}_*"):
            p.unlink(missing_ok=True)
        if isinstance(e, (OSError, SyntaxError, ValueError)):
            raise AssetError("The image data is corrupted or incomplete") from e
        raise
    db.run("UPDATE projects SET updated_at=? WHERE id=?", (db.now(), project_id))
    return db.row("SELECT * FROM assets WHERE id=?", (aid,)), False


def _tags_for(ids: list[int]) -> dict[int, list[str]]:
    if not ids:
        return {}
    out: dict[int, list[str]] = {i: [] for i in ids}
    q = ",".join("?" * len(ids))
    for r in db.rows(f"SELECT at.asset_id, t.name FROM asset_tags at JOIN tags t ON t.id=at.tag_id "
                     f"WHERE at.asset_id IN ({q}) ORDER BY t.name", ids):
        out[r["asset_id"]].append(r["name"])
    return out


def view(row: dict, tags: list[str] | None = None) -> dict:
    """API representation: adds URLs, hides filesystem paths."""
    a = {k: v for k, v in row.items() if k not in ("original_path", "processed_path", "thumb_path", "processed_thumb_path")}
    aid = row["id"]
    stamp = row.get("processed_at") or row.get("created_at") or ""
    a["has_original"] = bool(row.get("original_path"))
    a["has_processed"] = bool(row.get("processed_path"))
    a["original_url"] = f"/api/assets/{aid}/original"
    a["thumb_url"] = f"/api/assets/{aid}/thumb"
    a["processed_url"] = f"/api/assets/{aid}/processed?v={stamp}" if row.get("processed_path") else None
    a["processed_thumb_url"] = f"/api/assets/{aid}/processed-thumb?v={stamp}" if row.get("processed_thumb_path") else None
    a["tags"] = tags if tags is not None else _tags_for([aid])[aid]
    return a


def get(asset_id: int) -> dict | None:
    r = db.row("SELECT * FROM assets WHERE id=?", (asset_id,))
    return view(r) if r else None


def list_assets(*, q: str | None = None, project_id: int | None = None, status: str | None = None,
                fmt: str | None = None, min_width: int | None = None, min_height: int | None = None,
                tag: str | None = None, origin: str | None = None, sort: str = "created", order: str = "desc",
                limit: int = 60, offset: int = 0, ids: list[int] | None = None) -> dict:
    where, args = ["1=1"], []
    if ids:
        where.append(f"a.id IN ({','.join('?' * len(ids))})")
        args += ids
    if q:
        where.append("(a.name LIKE ? OR a.source_page_url LIKE ? OR a.source_image_url LIKE ?)")
        args += [f"%{q}%"] * 3
    if project_id:
        where.append("a.project_id=?"); args.append(project_id)
    if status:
        where.append("a.processing_status=?"); args.append(status)
    if fmt:
        where.append("a.file_format=?"); args.append(fmt.lower())
    if min_width:
        where.append("a.width>=?"); args.append(min_width)
    if min_height:
        where.append("a.height>=?"); args.append(min_height)
    if origin:
        where.append("a.origin=?"); args.append(origin)
    if tag:
        where.append("EXISTS(SELECT 1 FROM asset_tags at JOIN tags t ON t.id=at.tag_id WHERE at.asset_id=a.id AND t.name=?)")
        args.append(tag)
    w = " AND ".join(where)
    col = SORTS.get(sort, SORTS["created"])
    direction = "ASC" if order.lower() == "asc" else "DESC"
    total = db.scalar(f"SELECT COUNT(*) FROM assets a WHERE {w}", args)
    items = db.rows(f"SELECT a.* FROM assets a WHERE {w} ORDER BY {col} {direction}, a.id DESC LIMIT ? OFFSET ?",
                    [*args, max(1, min(limit, 500)), max(0, offset)])
    tags = _tags_for([i["id"] for i in items])
    return {"total": total, "items": [view(i, tags[i["id"]]) for i in items]}


def set_tags(asset_id: int, names: list[str]) -> None:
    clean = []
    for n in names:
        n = re.sub(r"\s+", " ", n.strip())[:40]
        if n and n.lower() not in [c.lower() for c in clean]:
            clean.append(n)
    if len(clean) > 30:
        raise AssetError("An asset can have at most 30 tags")
    with db.tx():
        db.run("DELETE FROM asset_tags WHERE asset_id=?", (asset_id,))
        for n in clean:
            db.run("INSERT OR IGNORE INTO tags(name) VALUES(?)", (n,))
            tid = db.scalar("SELECT id FROM tags WHERE name=?", (n,))
            db.run("INSERT OR IGNORE INTO asset_tags(asset_id, tag_id) VALUES(?,?)", (asset_id, tid))
        db.run("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM asset_tags)")


def all_tags() -> list[dict]:
    return db.rows("SELECT t.name, COUNT(at.asset_id) AS count FROM tags t JOIN asset_tags at ON at.tag_id=t.id "
                   "GROUP BY t.id ORDER BY t.name")


def _unlink(rel_path: str | None) -> None:
    try:
        p = config.resolve(rel_path)
        if p and p.exists():
            p.unlink()
    except (OSError, ValueError):
        pass


def delete_assets(ids: list[int]) -> int:
    if not ids:
        return 0
    q = ",".join("?" * len(ids))
    for r in db.rows(f"SELECT * FROM assets WHERE id IN ({q})", ids):
        for k in ("original_path", "processed_path", "thumb_path", "processed_thumb_path"):
            _unlink(r.get(k))
    with db.tx() as c:
        n = c.execute(f"DELETE FROM assets WHERE id IN ({q})", ids).rowcount
        c.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM asset_tags)")
    return n


def export_zip(asset_ids: list[int], kind: str = "processed") -> Path:
    """Build a ZIP in data/exports. kind: processed | original | both."""
    if kind not in ("processed", "original", "both", "best"):
        raise AssetError("kind must be processed, original, both or best")
    if not asset_ids:
        raise AssetError("Select at least one asset to export")
    naming = settings.get("output.export_naming")
    q = ",".join("?" * len(asset_ids))
    rows = db.rows(f"SELECT a.*, p.name AS project_name FROM assets a JOIN projects p ON p.id=a.project_id "
                   f"WHERE a.id IN ({q})", asset_ids)
    config.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out = config.EXPORTS_DIR / f"imageforge-export-{datetime.now():%Y%m%d-%H%M%S}.zip"
    used: set[str] = set()
    count = 0

    def arc(a: dict, sub: str, ext: str) -> str:
        name = f"{a['id']}_{a['name']}" if naming == "id_name" else a["name"]
        folder = slugify(a["project_name"]) + "/" if naming == "project_folders" else ""
        path = f"{folder}{sub}{name}.{ext}"
        n = 1
        while path.lower() in used:
            n += 1
            path = f"{folder}{sub}{name}-{n}.{ext}"
        used.add(path.lower())
        return path

    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:       # images are already compressed
        for a in rows:
            k = kind
            if kind == "best":                               # background-removed PNG when there is one, otherwise the image itself
                pp = config.resolve(a["processed_path"]) if a["processed_path"] else None
                k = "processed" if pp and pp.exists() else "original"
            if k in ("processed", "both") and a["processed_path"]:
                p = config.resolve(a["processed_path"])
                if p and p.exists():
                    z.write(p, arc(a, "processed/" if k == "both" else "", "png")); count += 1
            if k in ("original", "both") and a["original_path"]:
                p = config.resolve(a["original_path"])
                if p and p.exists():
                    z.write(p, arc(a, "original/" if k == "both" else "", a["file_format"] or "jpg")); count += 1
    if count == 0:
        out.unlink(missing_ok=True)
        raise AssetError("None of the selected assets has a " + ("processed image" if kind == "processed" else "file") + " to export")
    return out


def storage_usage() -> dict:
    def size(d: Path) -> int:
        total = 0
        if d.exists():
            for root, _, files in os.walk(d):
                for f in files:
                    try:
                        total += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
        return total
    parts = {"originals": size(config.ORIGINALS_DIR), "processed": size(config.PROCESSED_DIR),
             "thumbnails": size(config.THUMBS_DIR), "videos": size(config.VIDEOS_DIR), "cache": size(config.CACHE_DIR), "exports": size(config.EXPORTS_DIR)}
    parts["total"] = sum(parts.values())
    return parts


def trim_cache() -> None:
    """Delete the oldest cached previews until the cache fits the configured limit."""
    limit = settings.get("storage.max_cache_mb") * 1024 * 1024
    files = []
    for root, _, names in os.walk(config.CACHE_DIR):
        for n in names:
            p = Path(root) / n
            try:
                st = p.stat()
                files.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    total = sum(s for _, s, _ in files)
    for _, s, p in sorted(files):
        if total <= limit:
            break
        try:
            p.unlink()
            total -= s
        except OSError:
            pass


def clear_cache() -> int:
    n = 0
    for root, _, names in os.walk(config.CACHE_DIR):
        for name in names:
            try:
                os.unlink(os.path.join(root, name)); n += 1
            except OSError:
                pass
    return n
