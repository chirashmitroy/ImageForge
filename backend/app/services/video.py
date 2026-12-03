"""Videos: download (yt-dlp), library records, and frame-by-frame background removal.

Background removal pipeline (three overlapped stages, so the GPU is never waiting for the disk):

    ffmpeg decode  ->  [reader thread]  ->  RMBG on GPU + temporal smoothing + compositing  ->  [writer thread]  ->  ffmpeg encode
"""
from __future__ import annotations

import gc
import logging
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from PIL import Image

from .. import config, db, settings
from . import asset_manager, background_removal as bgr
from .job_manager import JobCancelled, JobContext, bus, manager
from .video_discovery import clean_error, ydl_base_opts, _import_ydl
from .video_tools import (VideoError, encoders, extract_frame, ffmpeg_exe, fps_arg, popen_kwargs, probe_media)

log = logging.getLogger(__name__)

FORMATS = {
    "webm_alpha": {"ext": "webm", "alpha": True, "encoder": "libvpx-vp9"},
    "mov_alpha": {"ext": "mov", "alpha": True, "encoder": "prores_ks"},
    "mp4_color": {"ext": "mp4", "alpha": False, "encoder": "libx264"},
    "mp4_matte": {"ext": "mp4", "alpha": False, "encoder": "libx264"},
}
VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".flv", ".wmv", ".ts", ".mpg", ".mpeg", ".ogv", ".3gp"}


def _changed() -> None:
    bus.publish({"type": "changed", "scope": "videos"})


# ----------------------------------------------------------------------------- records
def view(r: dict) -> dict:
    drop = {"original_path", "processed_path", "thumb_path", "processed_thumb_path", "item_key"}
    out = {k: v for k, v in r.items() if k not in drop}
    ver = (r.get("processed_at") or r.get("created_at") or "")[-8:].replace(":", "")
    out["has_audio"] = bool(r.get("has_audio"))
    out["original_url"] = f"/api/videos/{r['id']}/original" if r.get("original_path") else None
    out["processed_url"] = f"/api/videos/{r['id']}/processed?v={ver}" if r.get("processed_path") else None
    out["thumb_url"] = f"/api/videos/{r['id']}/thumb" if r.get("thumb_path") else None
    out["processed_thumb_url"] = f"/api/videos/{r['id']}/processed-thumb?v={ver}" if r.get("processed_thumb_path") else None
    return out


def get(video_id: int) -> dict | None:
    return db.row("SELECT * FROM videos WHERE id=?", (video_id,))


def list_videos(project_id: int | None = None, q: str | None = None, status: str | None = None,
                sort: str = "created", limit: int = 500) -> list[dict]:
    where, args = [], []
    if project_id:
        where.append("project_id=?")
        args.append(project_id)
    if q:
        where.append("(name LIKE ? OR title LIKE ? OR source_page_url LIKE ?)")
        args += [f"%{q}%"] * 3
    if status == "processed":
        where.append("processing_status='done'")
    elif status in ("queued", "processing", "failed", "none"):
        where.append("(processing_status=? OR status=?)")
        args += [status, status]
    order = {"created": "created_at DESC", "duration": "COALESCE(duration,0) DESC", "size": "COALESCE(file_size,0) DESC",
             "name": "name COLLATE NOCASE"}.get(sort, "created_at DESC")
    sql = "SELECT * FROM videos" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order} LIMIT ?"
    return [view(r) for r in db.rows(sql, [*args, max(1, min(limit, 2000))])]


def _files_of(r: dict) -> list[Path]:
    out = []
    for key in ("original_path", "processed_path", "thumb_path", "processed_thumb_path"):
        try:
            p = config.resolve(r.get(key))
        except ValueError:
            p = None
        if p:
            out.append(p)
    return out


def delete_videos(ids: list[int]) -> int:
    n = 0
    for vid in ids:
        r = get(vid)
        if not r:
            continue
        for p in _files_of(r):
            p.unlink(missing_ok=True)
        shutil.rmtree(config.VIDEO_TMP_DIR / str(vid), ignore_errors=True)
        db.run("DELETE FROM videos WHERE id=?", (vid,))
        n += 1
    if n:
        _changed()
    return n


def rename(video_id: int, name: str) -> dict | None:
    name = asset_manager.slugify(name, 100)
    db.update("videos", video_id, name=name)
    r = get(video_id)
    _changed()
    return view(r) if r else None


def _finish_original(vid: int, project_id: int, src: Path, slug: str) -> dict:
    """Move a finished download into the library folder, read its facts, make a thumbnail."""
    info = probe_media(src)
    dest_dir = config.VIDEO_ORIGINALS_DIR / str(project_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{vid}_{slug}{src.suffix.lower()}"
    shutil.move(str(src), dest)
    thumb = config.THUMBS_DIR / f"v{vid}.webp"
    tmp_jpg = config.VIDEO_TMP_DIR / f"{vid}_thumb.jpg"
    at = min(1.0, (info["duration"] or 2) * 0.1)
    if extract_frame(dest, tmp_jpg, at) or extract_frame(dest, tmp_jpg, 0):
        try:
            asset_manager.make_thumbnail(tmp_jpg, thumb)
        except Exception:
            log.exception("Thumbnail failed for video %s", vid)
            thumb = None
        tmp_jpg.unlink(missing_ok=True)
    else:
        thumb = None
    return {"original_path": config.rel(dest), "thumb_path": config.rel(thumb) if thumb and thumb.exists() else None,
            "width": info["width"], "height": info["height"], "duration": info["duration"], "fps": info["fps"],
            "has_audio": 1 if info["has_audio"] else 0, "file_format": dest.suffix.lstrip(".").lower(),
            "file_size": dest.stat().st_size}


# ----------------------------------------------------------------------------- download
def format_selector(quality: str) -> str:
    if quality.isdigit():
        h = int(quality)
        return f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    return "bv*+ba/b"


def download_item(ctx: JobContext, item: dict, project_id: int, quality: str, report) -> int:
    """Download one video into the library. Returns the new video id. Raises on failure."""
    yt_dlp = _import_ydl()
    if item.get("audio_only"):
        raise VideoError("This link only contains audio; video downloads are supported here")
    if item.get("live"):
        raise VideoError("Live streams cannot be downloaded")
    key = item["id"]
    existing = db.row("SELECT id FROM videos WHERE job_id=? AND item_key=?", (ctx.id, key))
    title = (item.get("title") or "video").strip()
    if existing:
        vid = existing["id"]
        db.update("videos", vid, status="downloading", error_message=None, progress=0)
    else:
        vid = db.run("INSERT INTO videos(project_id,job_id,item_key,name,title,origin,source_page_url,source_video_url,extractor,"
                     "status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (project_id, ctx.id, key, asset_manager.slugify(title, 80), title[:300], "web", item.get("page_url"),
                      item["url"], item.get("extractor"), "downloading", db.now()))
    _changed()
    tmp = config.VIDEO_TMP_DIR / str(vid)
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    state = {"files_done": 0}
    limit = settings.get("video.max_file_mb") * 1024 * 1024

    def hook(d: dict) -> None:
        ctx.check_cancel()                                    # JobCancelled aborts the download
        expected = max(1, len((d.get("info_dict") or {}).get("requested_formats") or [1]))
        if d["status"] == "finished":
            state["files_done"] += 1
            frac = min(0.98, state["files_done"] / expected)
            report(frac, f"{title[:60]}: processing")
            return
        if d["status"] != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if total:
            f = (d.get("downloaded_bytes") or 0) / total
        elif d.get("fragment_count"):
            f = (d.get("fragment_index") or 0) / d["fragment_count"]
        else:
            f = 0.0
        frac = min(0.98, (state["files_done"] + min(1.0, f)) / expected)
        speed = d.get("speed")
        text = f"{title[:60]}: {int(frac * 100)}%" + (f" ({speed / 1048576:.1f} MB/s)" if speed else "")
        report(frac, text)

    opts = ydl_base_opts()
    opts.update({
        "outtmpl": str(tmp / "video.%(ext)s"), "format": format_selector(quality),
        "format_sort": ["res", "vcodec:h264", "acodec:aac"], "merge_output_format": "mp4/mkv",
        "max_filesize": limit, "progress_hooks": [hook], "concurrent_fragment_downloads": 4,
        "overwrites": True, "noplaylist": True, "windowsfilenames": True, "writethumbnail": False,
    })
    if item.get("referer"):
        opts["http_headers"]["Referer"] = item["referer"]
    ff = ffmpeg_exe()
    if os.path.isabs(ff):
        opts["ffmpeg_location"] = ff                          # yt-dlp accepts the binary path itself
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(item["url"], download=True)
        files = sorted((p for p in tmp.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS | {".m4a", ".mp3"}
                        and not p.name.endswith((".part", ".ytdl"))), key=lambda p: p.stat().st_size, reverse=True)
        if not files:
            raise VideoError("The download finished but no video file was produced")
        src = files[0]
        if src.stat().st_size > limit:
            raise VideoError(f"The video is larger than the {limit // 1048576} MB limit (Settings > Video)")
        slug = asset_manager.slugify(title, 80)
        facts = _finish_original(vid, project_id, src, slug)
        facts["title"] = ((info or {}).get("title") or title)[:300]
        db.update("videos", vid, status="ready", progress=1.0, error_message=None, **facts,
                  extractor=(info or {}).get("extractor_key") or item.get("extractor"))
    except JobCancelled:
        raise
    except yt_dlp.utils.DownloadError as e:
        cause = getattr(e, "exc_info", None)
        if cause and cause[1] is not None and isinstance(cause[1], JobCancelled):
            raise cause[1]
        raise VideoError(clean_error(e)) from None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.info("Downloaded video %s (%s) in %.1fs", vid, title, time.perf_counter() - t0)
    _changed()
    return vid


def _mark_failed(vid_key: tuple[int, str], message: str) -> None:
    db.run("UPDATE videos SET status='failed', error_message=? WHERE job_id=? AND item_key=?", (message[:500], *vid_key))
    _changed()


def handle_video_download(ctx: JobContext) -> None:
    items: list[dict] = ctx.payload["items"]
    quality = str(ctx.payload.get("quality") or settings.get("video.quality"))
    project_id = ctx.project_id
    ctx.set_total(len(items))
    ctx.result["output_dir"] = "videos"
    done = set(ctx.result.get("done", []))
    todo = [i for i in items if i["id"] not in done]
    fractions: dict[str, float] = {}
    last_flush = [0.0]
    cancelled = False

    def report_for(key: str):
        def report(frac: float, text: str) -> None:
            now = time.monotonic()
            with ctx.lock:
                fractions[key] = frac
                if now - last_flush[0] < 0.7:
                    return
                last_flush[0] = now
                progress = min(0.995, (ctx.done + ctx.failed + sum(fractions.values())) / max(1, ctx.total))
                ctx.flush(progress=round(progress, 4), current_item=text[:300])
        return report

    def work(item: dict) -> None:
        ctx.check_cancel()
        key = item["id"]
        try:
            vid = download_item(ctx, item, project_id, quality, report_for(key))
        except JobCancelled:
            raise
        except Exception as e:
            msg = str(e) or type(e).__name__
            if not isinstance(e, VideoError):
                log.exception("Video download failed: %s", item.get("url"))
                msg = f"Unexpected error: {type(e).__name__}: {msg}"
            _mark_failed((ctx.id, key), msg)
            with ctx.lock:
                fractions.pop(key, None)
            raise VideoError(msg) from None
        with ctx.lock:
            fractions.pop(key, None)
            ctx.result.setdefault("videos", []).append(vid)
        ctx.item_done(key)

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="vdl") as pool:
        futures = {pool.submit(work, i): i for i in todo}
        for f in as_completed(futures):
            try:
                f.result()
            except JobCancelled:
                cancelled = True
            except Exception as e:
                ctx.item_failed(futures[f]["id"], str(e) or type(e).__name__)
    if cancelled:
        db.run("UPDATE videos SET status='failed', error_message='Cancelled' WHERE job_id=? AND status='downloading'", (ctx.id,))
        _changed()
        raise JobCancelled()
    _changed()
    ids = ctx.result.get("videos", [])
    if ctx.payload.get("remove_background") and ids:
        submit_video_bg(ids, ctx.payload.get("bg_options") or {}, project_id)


# ----------------------------------------------------------------------------- import
def import_file(src: Path, original_name: str, project_id: int) -> dict:
    """Register a user-supplied video file (already saved at src) in the library."""
    stem = asset_manager.slugify(Path(original_name).stem, 80)
    vid = db.run("INSERT INTO videos(project_id,name,title,origin,status,created_at) VALUES(?,?,?,?,?,?)",
                 (project_id, stem, Path(original_name).stem[:300], "import", "downloading", db.now()))
    try:
        facts = _finish_original(vid, project_id, src, stem)
        db.update("videos", vid, status="ready", progress=1.0, **facts)
    except Exception:
        db.run("DELETE FROM videos WHERE id=?", (vid,))
        src.unlink(missing_ok=True)
        raise
    _changed()
    return view(get(vid))


# ----------------------------------------------------------------------------- background removal
def _even(n: float) -> int:
    n = int(round(n))
    return max(2, n - (n % 2))


def _hex_rgb(s: str) -> tuple[int, int, int]:
    s = (s or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(c * 2 for c in s)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        raise VideoError("Background color must be a hex value such as #00ff00")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def resolve_options(opts: dict | None) -> dict:
    opts = opts or {}
    fmt = opts.get("format") or settings.get("video.bg_format")
    if fmt not in FORMATS:
        raise VideoError(f"Unknown output format '{fmt}'")
    return {
        "format": fmt,
        "color": opts.get("color") or settings.get("video.bg_color"),
        "smooth": max(0, min(90, int(opts.get("smooth", settings.get("video.bg_smooth"))))),
        "max_side": max(0, int(opts.get("max_side", settings.get("video.bg_max_side")))),
        "fps_cap": max(0, int(opts.get("fps_cap", settings.get("video.bg_fps_cap")))),
        "quality": max(10, min(45, int(opts.get("quality", settings.get("video.bg_quality"))))),
    }


def _encoder_args(fmt: str, quality: int, has_audio: bool) -> list[str]:
    if fmt == "webm_alpha":
        a = ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", str(quality), "-row-mt", "1",
             "-deadline", "realtime", "-cpu-used", "5", "-auto-alt-ref", "0", "-threads", "0"]
        return a + (["-c:a", "libopus", "-b:a", "128k"] if has_audio else [])
    if fmt == "mov_alpha":
        a = ["-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-vendor", "apl0"]
        return a + (["-c:a", "pcm_s16le"] if has_audio else [])
    a = ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(max(12, min(30, quality - 8))), "-pix_fmt", "yuv420p",
         "-movflags", "+faststart"]
    return a + (["-c:a", "aac", "-b:a", "160k"] if has_audio else [])


def _put(q: queue.Queue, item, stop: threading.Event) -> bool:
    while True:
        try:
            q.put(item, timeout=0.3)
            return True
        except queue.Full:
            if stop.is_set():
                return False


def _get(q: queue.Queue, stop: threading.Event):
    while True:
        try:
            return q.get(timeout=0.3)
        except queue.Empty:
            if stop.is_set():
                return None


def _tail(f) -> str:
    try:
        f.flush()
        f.seek(0)
        data = f.read()[-1500:].decode("utf-8", "replace").strip()
    except Exception:
        return ""
    return data


def process_video(v: dict, options: dict, on_progress, cancelled) -> dict:
    """Remove the background of every frame. on_progress(frac, fps) / cancelled() are called from the working loop."""
    o = resolve_options(options)
    spec = FORMATS[o["format"]]
    enc_names = encoders()
    if spec["encoder"] not in enc_names:
        raise VideoError(f"This ffmpeg build cannot encode {o['format']} (missing {spec['encoder']}). Choose another output format in Settings > Video.")
    bg_rgb = _hex_rgb(o["color"]) if o["format"] == "mp4_color" else None
    src = config.resolve(v["original_path"])
    if not src or not src.is_file():
        raise VideoError("The original video file is missing")
    eng = bgr.manager.ensure_loaded()
    info = probe_media(src)
    sw, sh = info["width"], info["height"]
    k = min(1.0, o["max_side"] / max(sw, sh)) if o["max_side"] else 1.0
    ow, oh = _even(sw * k), _even(sh * k)
    out_fps = min(info["fps"], o["fps_cap"]) if o["fps_cap"] else info["fps"]
    est_frames = int(info["duration"] * out_fps) if info["duration"] else None
    frame_bytes = ow * oh * 3

    slug = asset_manager.slugify(v["name"], 80)
    dest_dir = config.VIDEO_PROCESSED_DIR / str(v["project_id"])
    dest_dir.mkdir(parents=True, exist_ok=True)
    # a new name per run: Windows will not replace a file the browser is still playing
    dest = dest_dir / f"{v['id']}_{slug}_{o['format']}_{int(time.time())}.{spec['ext']}"
    partial = dest.with_name(f"{dest.stem}.partial{dest.suffix}")
    partial.unlink(missing_ok=True)

    ff = ffmpeg_exe()
    dec_cmd = [ff, "-v", "error", "-nostdin", "-i", str(src), "-an", "-sn", "-vf",
               f"fps={fps_arg(out_fps)},scale={ow}:{oh}:flags=lanczos", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    in_pix = {"webm_alpha": "rgba", "mov_alpha": "rgba", "mp4_color": "rgb24", "mp4_matte": "gray"}[o["format"]]
    enc_cmd = [ff, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", in_pix, "-s", f"{ow}x{oh}",
               "-framerate", fps_arg(out_fps), "-i", "-"]
    if info["has_audio"]:
        enc_cmd += ["-i", str(src), "-map", "0:v:0", "-map", "1:a:0?"]
    enc_cmd += _encoder_args(o["format"], o["quality"], info["has_audio"]) + [str(partial)]

    dec_err, enc_err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    dec = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=dec_err, stdin=subprocess.DEVNULL,
                           bufsize=frame_bytes * 2, **popen_kwargs())
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=enc_err, **popen_kwargs())

    stop = threading.Event()
    q_in: queue.Queue = queue.Queue(maxsize=6)
    q_out: queue.Queue = queue.Queue(maxsize=6)
    problems: list[str] = []

    def reader() -> None:
        try:
            while not stop.is_set():
                buf = dec.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                if not _put(q_in, buf, stop):
                    break
        except Exception as e:                                # noqa: BLE001
            problems.append(f"reader: {e}")
        finally:
            _put(q_in, None, stop)

    def writer() -> None:
        try:
            while True:
                data = _get(q_out, stop)
                if data is None:
                    break
                enc.stdin.write(data)
        except (BrokenPipeError, OSError) as e:
            problems.append(f"The encoder stopped unexpectedly ({e})")
            stop.set()
        finally:
            try:
                enc.stdin.close()
            except Exception:
                pass

    t_read = threading.Thread(target=reader, name="vid-read", daemon=True)
    t_write = threading.Thread(target=writer, name="vid-write", daemon=True)
    t_read.start()
    t_write.start()

    smooth = o["smooth"] / 100.0
    prev_mask: np.ndarray | None = None
    prev_small: np.ndarray | None = None
    n = 0
    thumb_at = max(0, int((est_frames or 150) * 0.1))
    thumb_img: Image.Image | None = None
    t0 = time.perf_counter()
    last_report = 0.0
    failure: BaseException | None = None
    try:
        while True:
            buf = _get(q_in, stop)
            if buf is None:
                break
            if n % 8 == 0 and cancelled():
                raise JobCancelled()
            if problems:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(oh, ow, 3)
            mask = np.asarray(eng.predict(Image.fromarray(frame)), dtype=np.float32)
            small = frame[::32, ::32].astype(np.int16)
            cut = prev_small is not None and float(np.abs(small - prev_small).mean()) > 45.0
            prev_small = small
            if smooth and prev_mask is not None and not cut and prev_mask.shape == mask.shape:
                mask = smooth * prev_mask + (1.0 - smooth) * mask
            prev_mask = mask
            alpha = np.where(mask < 8, 0.0, np.where(mask > 247, 255.0, mask)).astype(np.uint8)

            fmt = o["format"]
            if fmt in ("webm_alpha", "mov_alpha"):
                out = np.empty((oh, ow, 4), np.uint8)
                out[..., :3] = frame
                out[..., 3] = alpha
                data = out.tobytes()
            elif fmt == "mp4_color":
                a = alpha[..., None].astype(np.uint16)
                bg = np.array(bg_rgb, np.uint16)
                data = ((frame.astype(np.uint16) * a + bg * (255 - a) + 127) // 255).astype(np.uint8).tobytes()
            else:
                data = alpha.tobytes()
            if not _put(q_out, data, stop):
                break
            if n == 0 or n == thumb_at:
                rgba = np.dstack([frame, alpha])
                thumb_img = Image.fromarray(rgba, "RGBA")
                thumb_img.thumbnail((settings.get("output.thumbnail_size"),) * 2, Image.LANCZOS)
            n += 1
            now = time.perf_counter()
            if now - last_report > 0.5:
                last_report = now
                on_progress(min(0.99, n / est_frames) if est_frames else 0.0, n / max(0.001, now - t0))
        # normal end of input
        _put(q_out, None, stop)
        t_write.join(timeout=600)
        enc.wait(timeout=600)
        dec.wait(timeout=30)
    except BaseException as e:                                # noqa: BLE001 (cancel and errors both clean up)
        failure = e
    finally:
        stop.set()
        for p in (dec, enc):
            if p.poll() is None:
                p.kill()
        for pipe in (dec.stdout, enc.stdin):
            try:
                pipe.close()
            except Exception:
                pass
        t_read.join(timeout=5)
        t_write.join(timeout=5)
    if failure is not None:
        partial.unlink(missing_ok=True)
        if isinstance(failure, (JobCancelled, KeyboardInterrupt)):
            raise failure
        if isinstance(failure, subprocess.TimeoutExpired):
            raise VideoError("Encoding timed out") from None
        raise failure
    if n == 0:
        partial.unlink(missing_ok=True)
        raise VideoError("No frames could be decoded from this video" + (f": {_tail(dec_err)[-300:]}" if _tail(dec_err) else ""))
    if problems or enc.returncode not in (0, None):
        msg = _tail(enc_err) or _tail(dec_err) or "; ".join(problems) or "ffmpeg failed"
        partial.unlink(missing_ok=True)
        raise VideoError(f"Encoding failed: {msg[-400:]}")
    if not partial.is_file() or partial.stat().st_size == 0:
        raise VideoError("The encoder produced no output")
    chk = probe_media(partial)
    if abs(chk["width"] - ow) > 1 or abs(chk["height"] - oh) > 1:
        partial.unlink(missing_ok=True)
        raise VideoError("Output validation failed (unexpected size)")
    os.replace(partial, dest)

    thumb_rel = None
    if thumb_img is not None:
        tp = config.THUMBS_DIR / f"v{v['id']}_p.webp"
        tp.parent.mkdir(parents=True, exist_ok=True)
        thumb_img.save(tp, format="WEBP", quality=85, method=4)
        thumb_rel = config.rel(tp)
    gc.collect()
    seconds = time.perf_counter() - t0
    return {"path": config.rel(dest), "thumb": thumb_rel, "size": dest.stat().st_size, "frames": n, "seconds": seconds,
            "fps": n / max(seconds, 0.001), "format": o["format"], "width": ow, "height": oh,
            "provider": bgr.manager.info.get("provider"), "model": bgr.manager.info.get("model")}


def submit_video_bg(video_ids: list[int], options: dict, project_id: int | None) -> int:
    ids = list(dict.fromkeys(video_ids))
    if not ids:
        raise VideoError("No videos selected")
    o = resolve_options(options)              # validates early so the user sees problems immediately
    st = bgr.manager.status()
    if not st.get("loaded") and not st.get("model_file") and settings.get("ai.engine") != "rembg":
        raise VideoError(st.get("problem") or "No background-removal model found. Put bria-rmbg-2.0.onnx in the models folder "
                         "(or choose another engine in Settings > AI Models), then try again.")
    q = ",".join("?" * len(ids))
    found = db.rows(f"SELECT id, project_id, status FROM videos WHERE id IN ({q})", ids)
    if len(found) != len(ids):
        raise VideoError("Some of the selected videos no longer exist")
    if any(f["status"] != "ready" for f in found):
        raise VideoError("Wait until the video has finished downloading")
    with db.tx() as c:
        c.execute(f"UPDATE videos SET processing_status='queued', processing_progress=0, error_message=NULL WHERE id IN ({q})", ids)
    _changed()
    title = "Remove video background" + (f" ({len(ids)} videos)" if len(ids) > 1 else "")
    return manager.submit("video_bg", {"video_ids": ids, "options": o}, project_id=project_id or found[0]["project_id"],
                          title=title, total=len(ids))


def _reset_pending(ids: list[int]) -> None:
    for vid in ids:
        db.run("UPDATE videos SET processing_status=CASE WHEN processed_path IS NULL THEN 'none' ELSE 'done' END "
               "WHERE id=? AND processing_status IN ('queued','processing')", (vid,))


def handle_video_bg(ctx: JobContext) -> None:
    ids: list[int] = ctx.payload["video_ids"]
    options = ctx.payload.get("options") or {}
    done = set(ctx.result.get("done", []))
    todo = [i for i in ids if str(i) not in done]
    ctx.set_total(len(ids))
    ctx.result["output_dir"] = "videos"
    ctx.current("Loading model...")
    for vid in todo:
        db.run("UPDATE videos SET processing_status='queued', processing_progress=0 WHERE id=?", (vid,))
    try:
        bgr.manager.ensure_loaded()
    except Exception as e:
        msg = str(e) or type(e).__name__
        if not isinstance(e, bgr.ModelError):
            log.exception("Model load failed")
        for vid in todo:
            db.update("videos", vid, processing_status="failed", error_message=msg)
            ctx.item_failed(str(vid), msg)
        _changed()
        return
    try:
        for vid in todo:
            ctx.check_cancel()
            v = get(vid)
            if not v or not v["original_path"]:
                ctx.item_failed(str(vid), "The video was deleted")
                continue
            label = f"{v['name']} ({ctx.done + ctx.failed + 1}/{ctx.total})"
            db.update("videos", vid, processing_status="processing", processing_progress=0, error_message=None)
            _changed()
            ctx.current(label)
            state = {"t": 0.0, "pub": 0.0}

            def on_progress(frac: float, fps: float, vid=vid, label=label) -> None:
                now = time.monotonic()
                if now - state["t"] < 1.0:
                    return
                state["t"] = now
                db.update("videos", vid, processing_progress=round(frac, 4))
                with ctx.lock:
                    slow = "" if "CUDA" in str(bgr.manager.info.get("provider")) else " (running on the CPU: slow; see GPU setup in the README)"
                    ctx.flush(progress=round(min(0.995, (ctx.done + ctx.failed + frac) / max(1, ctx.total)), 4),
                              current_item=f"{label} - {int(frac * 100)}% at {fps:.1f} fps{slow}")
                if now - state["pub"] > 3:
                    state["pub"] = now
                    _changed()

            try:
                res = process_video(v, options, on_progress, ctx.cancelled)
                old = config.resolve(v.get("processed_path"))
                new_path = config.resolve(res["path"])
                if old and old != new_path:
                    try:
                        old.unlink(missing_ok=True)
                    except OSError:
                        log.info("Could not delete the previous result %s (in use); it will stay on disk", old)
                db.update("videos", vid, processing_status="done", processing_progress=1.0, processed_path=res["path"],
                          processed_thumb_path=res["thumb"], processed_size=res["size"], processed_format=res["format"],
                          model_name=res["model"], provider=res["provider"], processing_ms=int(res["seconds"] * 1000),
                          processed_at=db.now(), error_message=None)
                ctx.item_done(str(vid))
            except JobCancelled:
                raise
            except Exception as e:
                msg = str(e) or type(e).__name__
                if not isinstance(e, (bgr.ModelError, VideoError)):
                    log.exception("Video background removal failed for %s", vid)
                    msg = f"Unexpected error: {type(e).__name__}: {msg}"
                db.update("videos", vid, processing_status="failed", error_message=msg[:500])
                ctx.item_failed(str(vid), msg)
            _changed()
    except JobCancelled:
        _reset_pending(todo)
        _changed()
        raise


def register() -> None:
    manager.register("video_download", "io", handle_video_download)
    manager.register("video_bg", "gpu", handle_video_bg)
