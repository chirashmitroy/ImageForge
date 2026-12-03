"""Settings service: typed schema (also drives the Settings UI), SQLite persistence, in-memory cache."""
from __future__ import annotations

import json
import threading
from typing import Any

from . import db

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")

GROUPS = [
    ("general", "General"),
    ("extraction", "Extraction"),
    ("ai", "AI Models"),
    ("gpu", "GPU"),
    ("bg", "Background Removal"),
    ("video", "Video"),
    ("output", "Output"),
    ("storage", "Storage"),
    ("privacy", "Privacy"),
    ("advanced", "Advanced"),
    ("upscale", "Upscaling"),
]


def _s(key: str, type_: str, default: Any, label: str, help_: str = "", options: list | None = None,
       min_: int | None = None, max_: int | None = None) -> dict:
    return {"key": key, "group": key.split(".")[0], "type": type_, "default": default, "label": label,
            "help": help_, "options": options, "min": min_, "max": max_}


SCHEMA: list[dict] = [
    _s("general.default_mode", "select", "select", "Default extractor mode",
       "Selection mode lets you review candidates. Quick mode picks the best one automatically.",
       ["select", "quick"]),
    _s("general.auto_remove_bg", "bool", False, "Remove background after download",
       "Automatically queue background removal for newly downloaded images."),

    _s("extraction.max_candidates", "int", 30, "Candidates per page", "How many image URLs to test on each page.", None, 5, 100),
    _s("extraction.min_dimension", "int", 200, "Minimum useful size (px)", "Images smaller than this on either side are ranked low and hidden by default.", None, 0, 4000),
    _s("extraction.timeout", "int", 15, "Request timeout (s)", "", None, 3, 120),
    _s("extraction.max_page_mb", "int", 8, "Max page size (MB)", "Pages larger than this are rejected.", None, 1, 64),
    _s("extraction.max_image_mb", "int", 60, "Max image size (MB)", "Images larger than this are rejected.", None, 1, 500),
    _s("extraction.try_upgrades", "bool", True, "Try higher-resolution variants",
       "Site adapters derive likely larger versions of thumbnails (Pinterest, Shopify, WordPress, Wikimedia...). Only real, accessible files are ever offered."),
    _s("extraction.page_concurrency", "int", 3, "Pages scanned in parallel", "", None, 1, 8),
    _s("extraction.probe_concurrency", "int", 8, "Images tested in parallel (per page)", "", None, 1, 24),
    _s("extraction.render_js", "select", "never", "Render JavaScript pages",
       "Needs the optional Playwright package. 'fallback' only renders when static HTML found almost no images.",
       ["never", "fallback", "always"]),
    _s("extraction.user_agent", "string", DEFAULT_UA, "User agent"),

    _s("ai.engine", "select", "auto", "Background removal engine",
       "'native' runs the BRIA RMBG-2.0 ONNX file directly. 'rembg' uses a rembg model session. 'auto' prefers native when the model file is found.",
       ["auto", "native", "rembg"]),
    _s("ai.model_path", "string", "", "BRIA ONNX model file",
       "Leave empty to auto-detect (models folder, then ~/.u2net)."),
    _s("ai.rembg_model", "select", "bria-rmbg", "rembg model name", "Used when the engine is 'rembg'.",
       ["bria-rmbg", "birefnet-general", "birefnet-portrait", "isnet-general-use", "u2net", "u2netp", "silueta"]),
    _s("ai.preload", "bool", False, "Load model at startup", "Uses GPU memory while the app is open, but the first job starts instantly."),

    _s("gpu.provider", "select", "auto", "Execution provider",
       "'auto' uses CUDA when available and falls back to CPU.", ["auto", "cuda", "cpu"]),
    _s("gpu.device_id", "int", 0, "CUDA device index", "", None, 0, 15),

    _s("bg.max_input_side", "int", 2048, "Model input limit (px)",
       "Very large images are matted on a downscaled copy and the mask is scaled back up; colors stay full resolution. 0 = never downscale.", None, 0, 8192),
    _s("bg.clean_alpha", "bool", True, "Clean faint mask noise", "Snaps nearly transparent / nearly opaque pixels to 0 / 255 without hardening soft edges."),

    _s("video.quality", "select", "1080", "Default download quality",
       "Highest video height to download. 'best' takes the largest available.", ["best", "2160", "1440", "1080", "720", "480", "360"]),
    _s("video.max_file_mb", "int", 4096, "Max video size (MB)", "Downloads and imports larger than this are refused.", None, 10, 51200),
    _s("video.cookies_browser", "select", "none", "Use my browser's sign-in cookies",
       "For sites where YOU are signed in (members-only or age-gated videos you can already watch). Firefox is the most reliable; close the browser first on Windows.",
       ["none", "firefox", "chrome", "edge", "brave"]),
    _s("video.ffmpeg_path", "string", "", "ffmpeg location", "Leave empty to use the ffmpeg that comes with the app."),
    _s("video.bg_format", "select", "webm_alpha", "Background removal output",
       "webm_alpha: transparent WebM (plays in browsers, most editors). mov_alpha: transparent ProRes 4444 (large, editing/After Effects). "
       "mp4_color: solid color background. mp4_matte: black/white mask video.",
       ["webm_alpha", "mov_alpha", "mp4_color", "mp4_matte"]),
    _s("video.bg_color", "string", "#00ff00", "Background color (mp4_color)", "Hex color, e.g. #00ff00 for chroma green."),
    _s("video.bg_smooth", "int", 35, "Temporal smoothing (%)", "Blends each frame's mask with the previous one to reduce flicker. 0 = off; high values can lag fast motion.", None, 0, 90),
    _s("video.bg_max_side", "int", 1920, "Processing size limit (px)", "Longer side of the output video. Smaller is faster. 0 = keep original size.", None, 0, 7680),
    _s("video.bg_fps_cap", "int", 0, "Frame rate limit", "Drop frames above this rate (for example 30) to speed things up. 0 = keep original.", None, 0, 120),
    _s("video.bg_quality", "int", 28, "Encoding quality (CRF)", "Lower = better quality and bigger files (15-40).", None, 10, 45),

    _s("upscale.tile", "int", 256, "AI tile size (px)", "Images are processed in tiles. Lower this if you run out of GPU memory (try 128). Ignored by models with a fixed size.", None, 64, 1024),
    _s("upscale.tile_overlap", "int", 16, "Tile overlap (px)", "Overlap between tiles, hides seams.", None, 0, 64),
    _s("upscale.max_output_mp", "int", 100, "Max image result (megapixels)", "Refuse results larger than this.", None, 4, 400),
    _s("upscale.video_max_side", "int", 3840, "Max video result (long side, px)", "Refuse video results larger than this.", None, 720, 7680),
    _s("upscale.video_crf", "int", 18, "Video quality (CRF)", "Lower = better quality and bigger files (14-28).", None, 10, 35),
    _s("upscale.format", "select", "png", "Image output format", "", ["png", "jpg", "webp"]),
    _s("upscale.jpg_quality", "int", 95, "JPG / WebP quality", "", None, 50, 100),
    _s("upscale.model_path", "string", "", "Custom upscaling model file", "Full path to an ESRGAN .onnx file. Leave empty to use any suitable file in the models folder."),

    _s("output.png_compress", "int", 4, "PNG compression (0-9)", "Lower is faster, higher is smaller.", None, 0, 9),
    _s("output.thumbnail_size", "int", 512, "Thumbnail size (px)", "", None, 128, 1024),
    _s("output.export_naming", "select", "name", "Export file names",
       "How files are named inside export ZIPs.", ["name", "id_name", "project_folders"]),

    _s("storage.max_cache_mb", "int", 1024, "Preview cache limit (MB)", "Oldest cached previews are deleted at startup when above this.", None, 64, 51200),

    _s("privacy.allow_private_hosts", "bool", False, "Allow private / local network URLs",
       "Off by default so crafted URLs cannot reach services on your own machine or network."),
    _s("privacy.send_referer", "bool", True, "Send page as referer when downloading images", "Many image hosts refuse hotlinked requests without it."),

    _s("advanced.log_level", "select", "INFO", "Log level", "", ["DEBUG", "INFO", "WARNING", "ERROR"]),
    _s("advanced.probe_kb", "int", 256, "Probe size (KB)", "How much of each image is read to learn its dimensions.", None, 16, 4096),
    _s("advanced.max_redirects", "int", 5, "Max redirects", "", None, 0, 10),
]

_BY_KEY = {s["key"]: s for s in SCHEMA}
_lock = threading.Lock()
_cache: dict[str, Any] | None = None
_listeners: list = []


def _load() -> dict[str, Any]:
    global _cache
    with _lock:
        if _cache is None:
            values = {s["key"]: s["default"] for s in SCHEMA}
            for r in db.rows("SELECT key, value FROM settings"):
                if r["key"] in values:
                    try:
                        values[r["key"]] = json.loads(r["value"])
                    except ValueError:
                        pass
            _cache = values
        return _cache


def get(key: str) -> Any:
    return _load()[key]


def all_values() -> dict[str, Any]:
    return dict(_load())


def on_change(fn) -> None:
    _listeners.append(fn)


def _coerce(spec: dict, value: Any) -> Any:
    t = spec["type"]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{spec['key']}: expected true/false")
        return value
    if t == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
            raise ValueError(f"{spec['key']}: expected a whole number")
        value = int(value)
        if spec["min"] is not None and value < spec["min"]:
            raise ValueError(f"{spec['key']}: minimum is {spec['min']}")
        if spec["max"] is not None and value > spec["max"]:
            raise ValueError(f"{spec['key']}: maximum is {spec['max']}")
        return value
    if t == "select":
        if value not in spec["options"]:
            raise ValueError(f"{spec['key']}: must be one of {', '.join(spec['options'])}")
        return value
    if not isinstance(value, str):
        raise ValueError(f"{spec['key']}: expected text")
    return value.strip()


def update(values: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for k, v in values.items():
        if k not in _BY_KEY:
            raise ValueError(f"Unknown setting: {k}")
        clean[k] = _coerce(_BY_KEY[k], v)
    cur = _load()
    changed = {k: v for k, v in clean.items() if cur.get(k) != v}
    if changed:
        with db.tx():
            for k, v in changed.items():
                db.run("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                       (k, json.dumps(v), db.now()))
        with _lock:
            cur.update(changed)
        for fn in _listeners:
            try:
                fn(set(changed))
            except Exception:  # listeners must never break saving
                pass
    return all_values()


def reset() -> dict[str, Any]:
    global _cache
    db.run("DELETE FROM settings")
    with _lock:
        _cache = None
    changed = set(_BY_KEY)
    for fn in _listeners:
        try:
            fn(changed)
        except Exception:
            pass
    return all_values()
