"""SQLite access: one connection per thread, WAL mode, versioned migrations."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Sequence

from . import config

_local = threading.local()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(config.DB_PATH, timeout=30, isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=30000")
        _local.conn = c
    return c


def rows(sql: str, args: Sequence[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def row(sql: str, args: Sequence[Any] = ()) -> dict | None:
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def scalar(sql: str, args: Sequence[Any] = ()) -> Any:
    r = conn().execute(sql, args).fetchone()
    return r[0] if r else None


def run(sql: str, args: Sequence[Any] = ()) -> int:
    """Execute a write; returns lastrowid."""
    return conn().execute(sql, args).lastrowid


def update(table: str, row_id: int, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    run(f"UPDATE {table} SET {cols} WHERE id=?", [*fields.values(), row_id])


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    c = conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
    except BaseException:
        c.execute("ROLLBACK")
        raise
    else:
        c.execute("COMMIT")


MIGRATIONS = ["""
CREATE TABLE projects(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE assets(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'web',
  source_page_url TEXT,
  source_image_url TEXT,
  original_path TEXT,
  processed_path TEXT,
  thumb_path TEXT,
  processed_thumb_path TEXT,
  width INTEGER,
  height INTEGER,
  file_format TEXT,
  file_size INTEGER,
  sha256 TEXT,
  processing_status TEXT NOT NULL DEFAULT 'none',
  model_name TEXT,
  provider TEXT,
  download_ms INTEGER,
  processing_ms INTEGER,
  error_message TEXT,
  created_at TEXT NOT NULL,
  processed_at TEXT
);
CREATE INDEX idx_assets_project ON assets(project_id);
CREATE INDEX idx_assets_sha ON assets(project_id, sha256);
CREATE INDEX idx_assets_created ON assets(created_at DESC);
CREATE TABLE jobs(
  id INTEGER PRIMARY KEY,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  job_type TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'queued',
  progress REAL NOT NULL DEFAULT 0,
  current_item TEXT,
  total_items INTEGER NOT NULL DEFAULT 0,
  done_items INTEGER NOT NULL DEFAULT 0,
  failed_items INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  payload TEXT NOT NULL DEFAULT '{}',
  result TEXT NOT NULL DEFAULT '{}',
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT,
  completed_at TEXT
);
CREATE INDEX idx_jobs_status ON jobs(status);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE tags(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE asset_tags(
  asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY(asset_id, tag_id)
);
CREATE TABLE scans(
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  page_url TEXT NOT NULL,
  final_url TEXT,
  page_title TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  error_message TEXT,
  adapters TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX idx_scans_job ON scans(job_id);
CREATE TABLE candidates(
  id INTEGER PRIMARY KEY,
  scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
  image_url TEXT NOT NULL,
  page_url TEXT NOT NULL,
  source_type TEXT NOT NULL,
  method TEXT NOT NULL,
  width INTEGER,
  height INTEGER,
  file_format TEXT,
  file_size INTEGER,
  score REAL NOT NULL DEFAULT 0,
  reasons TEXT NOT NULL DEFAULT '[]',
  rank INTEGER,
  status TEXT NOT NULL DEFAULT 'pending',
  error_message TEXT,
  selected INTEGER NOT NULL DEFAULT 0,
  head_hash TEXT,
  dup_of INTEGER,
  upgraded_from TEXT,
  asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX idx_candidates_scan ON candidates(scan_id);
""", """
CREATE TABLE videos(
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  job_id INTEGER,
  item_key TEXT,
  name TEXT NOT NULL,
  title TEXT,
  origin TEXT NOT NULL DEFAULT 'web',
  source_page_url TEXT,
  source_video_url TEXT,
  extractor TEXT,
  original_path TEXT,
  processed_path TEXT,
  thumb_path TEXT,
  processed_thumb_path TEXT,
  width INTEGER,
  height INTEGER,
  duration REAL,
  fps REAL,
  has_audio INTEGER NOT NULL DEFAULT 0,
  file_format TEXT,
  file_size INTEGER,
  processed_size INTEGER,
  processed_format TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  progress REAL NOT NULL DEFAULT 0,
  processing_status TEXT NOT NULL DEFAULT 'none',
  processing_progress REAL NOT NULL DEFAULT 0,
  model_name TEXT,
  provider TEXT,
  processing_ms INTEGER,
  error_message TEXT,
  created_at TEXT NOT NULL,
  processed_at TEXT
);
CREATE INDEX idx_videos_project ON videos(project_id);
CREATE INDEX idx_videos_job ON videos(job_id);
"""]


def migrate() -> None:
    c = conn()
    version = c.execute("PRAGMA user_version").fetchone()[0]
    for i in range(version, len(MIGRATIONS)):
        c.execute("BEGIN IMMEDIATE")
        try:
            for stmt in MIGRATIONS[i].split(";\n"):
                if stmt.strip():
                    c.execute(stmt)
            c.execute(f"PRAGMA user_version={i + 1}")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")
