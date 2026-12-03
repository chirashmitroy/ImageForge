"""Resolution upscaling for images and videos.

  ai       - an ESRGAN-style ONNX model run in tiles on the GPU
  classic  - Lanczos resampling with optional sharpening (no model needed)
"""
from __future__ import annotations

import gc
import io
import logging
import queue
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from .. import config, db, settings
from . import asset_manager, background_removal as bgr
from .job_manager import JobCancelled, JobContext, bus, manager
from .video import _even, _finish_original, _get, _put, _tail
from .video_tools import VideoError, ffmpeg_exe, fps_arg, popen_kwargs, probe_media

log = logging.getLogger(__name__)

SEGMENTATION_HINTS = ("rmbg", "bria", "u2net", "isnet", "birefnet", "silueta", "modnet", "segment", "matting")
MAX_FACTOR = 8.0


class UpscaleError(Exception):
    """User-presentable upscaling problem."""


def _changed(scope: str) -> None:
    bus.publish({"type": "changed", "scope": scope})


# ----------------------------------------------------------------------------- model files
def find_models() -> list[Path]:
    found: list[Path] = []
    custom = settings.get("upscale.model_path")
    if custom:
        p = Path(custom).expanduser()
        if not p.is_file():
            raise UpscaleError(f"The configured upscaling model does not exist: {p}")
        found.append(p)
    if config.MODELS_DIR.is_dir():
        for f in sorted(config.MODELS_DIR.glob("*.onnx")):
            if any(h in f.name.lower() for h in SEGMENTATION_HINTS) or f in found:
                continue
            found.append(f)

    def rank(f: Path) -> tuple:
        n = f.name.lower()
        return (0 if "esrgan" in n or "realesr" in n else 1, 0 if "general" in n or "x4v3" in n else 1, n)
    return sorted(found, key=rank) if not custom else found[:1] + sorted(found[1:], key=rank)


# ----------------------------------------------------------------------------- tiled engine
class TiledEngine:
    """Runs an image-to-image ONNX model (NCHW, RGB, 0..1) over any image size using overlapping tiles."""

    def __init__(self, path: Path, providers: list):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.log_severity_level = 3
        try:
            self.sess = ort.InferenceSession(str(path), sess_options=so, providers=providers)
        except Exception as e:
            raise UpscaleError(f"The model {path.name} could not be loaded: {str(e)[:200]}") from None
        inp = self.sess.get_inputs()[0]
        self.name = inp.name
        shape = inp.shape
        if len(shape) != 4:
            raise UpscaleError(f"{path.name} is not an image upscaler (expected a 4-D image input, got {shape}).")
        if isinstance(shape[1], int) and shape[1] != 3:
            raise UpscaleError(f"{path.name} expects {shape[1]} channels; only RGB (3-channel) models are supported.")
        self.fixed_h = shape[2] if isinstance(shape[2], int) and shape[2] > 0 else None
        self.fixed_w = shape[3] if isinstance(shape[3], int) and shape[3] > 0 else None
        self.dtype = np.float16 if "float16" in inp.type else np.float32
        self.lock = threading.Lock()
        self.scale = self._detect_scale(path.name)

    @property
    def provider(self) -> str:
        return self.sess.get_providers()[0]

    def infer(self, tile: np.ndarray) -> np.ndarray:
        x = np.ascontiguousarray(tile.transpose(2, 0, 1)[None]).astype(self.dtype)
        with self.lock:
            out = self.sess.run(None, {self.name: x})[0]
        out = np.asarray(out)
        if out.ndim != 4 or out.shape[1] != 3:
            raise UpscaleError(f"Unexpected model output shape {out.shape}")
        return np.clip(out[0].transpose(1, 2, 0).astype(np.float32), 0.0, 1.0)

    def _detect_scale(self, name: str) -> int:
        h, w = self.fixed_h or 32, self.fixed_w or 32
        out = self.infer(np.zeros((h, w, 3), np.float32))
        s = round(out.shape[0] / h)
        if s < 1 or out.shape[0] != h * s or out.shape[1] != w * s:
            raise UpscaleError(f"{name} does not scale by a whole factor (input {h}x{w}, output {out.shape[0]}x{out.shape[1]}).")
        return int(s)

    def upscale(self, rgb: np.ndarray, tile: int, overlap: int, progress=None, cancelled=None) -> np.ndarray:
        H, W = rgb.shape[:2]
        s = self.scale
        th, tw = self.fixed_h or tile, self.fixed_w or tile
        ov = max(0, min(overlap, (min(th, tw) - 8) // 2))
        core_h, core_w = th - 2 * ov, tw - 2 * ov
        mode = "reflect" if min(H, W) > ov else "edge"
        padded = np.pad(rgb, ((ov, ov), (ov, ov), (0, 0)), mode=mode) if ov else rgb
        out = np.empty((H * s, W * s, 3), np.uint8)
        ys, xs = range(0, H, core_h), range(0, W, core_w)
        total, n = len(ys) * len(xs), 0
        for y0 in ys:
            for x0 in xs:
                if cancelled and cancelled():
                    raise JobCancelled()
                h, w = min(core_h, H - y0), min(core_w, W - x0)
                crop = padded[y0:y0 + h + 2 * ov, x0:x0 + w + 2 * ov]
                ch, cw = crop.shape[:2]
                if self.fixed_h or self.fixed_w:
                    crop = np.pad(crop, ((0, th - ch), (0, tw - cw), (0, 0)), mode="edge")
                else:
                    ph, pw = (-ch) % 8, (-cw) % 8
                    if ph or pw:
                        crop = np.pad(crop, ((0, ph), (0, pw), (0, 0)), mode="edge")
                o = self.infer(crop.astype(np.float32) / 255.0)
                o = o[ov * s:(ov + h) * s, ov * s:(ov + w) * s]
                out[y0 * s:(y0 + h) * s, x0 * s:(x0 + w) * s] = (o * 255.0 + 0.5).astype(np.uint8)
                n += 1
                if progress:
                    progress(n / total)
        return out


class UpscalerManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: TiledEngine | None = None
        self._key: tuple | None = None
        self._info: dict = {}

    def resolve(self, model: str | None) -> Path:
        models = find_models()
        if not models:
            raise UpscaleError("No upscaling model found. Put an ESRGAN .onnx file (for example realesr-general-x4v3.onnx or "
                               "RealESRGAN_x4plus.onnx) into the models folder, or choose the Classic method.")
        if model:
            for m in models:
                if m.name == model:
                    return m
            raise UpscaleError(f"The model '{model}' is not in the models folder.")
        return models[0]

    def ensure_loaded(self, model: str | None = None) -> TiledEngine:
        with self._lock:
            path = self.resolve(model)
            key = (str(path), settings.get("gpu.provider"), settings.get("gpu.device_id"))
            if self._engine is not None and key == self._key:
                return self._engine
            self._engine, self._key, self._info = None, None, {}
            gc.collect()
            t0 = time.perf_counter()
            try:
                providers = bgr.provider_list(settings.get("gpu.provider"), settings.get("gpu.device_id"))
            except bgr.ModelError as e:
                raise UpscaleError(str(e)) from None
            eng = TiledEngine(path, providers)
            warning = None
            if any(isinstance(p, tuple) for p in providers) and eng.provider != "CUDAExecutionProvider":
                warning = "CUDA was available but ONNX Runtime fell back to the CPU (upscaling will be very slow). See the README GPU section."
            self._engine, self._key = eng, key
            self._info = {"model": path.name, "scale": eng.scale, "provider": eng.provider, "warning": warning,
                          "fixed_tile": eng.fixed_h, "load_ms": int((time.perf_counter() - t0) * 1000)}
            log.info("Upscaler loaded: %s (x%d) on %s", path.name, eng.scale, eng.provider)
            return eng

    def unload(self) -> None:
        with self._lock:
            self._engine, self._key, self._info = None, None, {}
            gc.collect()

    def status(self) -> dict:
        try:
            models = [{"file": f.name, "size_mb": round(f.stat().st_size / 1048576, 1)} for f in find_models()]
            problem = None
        except UpscaleError as e:
            models, problem = [], str(e)
        return {"loaded": self._engine is not None, "models": models, "problem": problem, **self._info}


engine = UpscalerManager()
settings.on_change(lambda keys: engine.unload() if any(k.startswith(("upscale.model", "gpu.")) for k in keys) else None)


# ----------------------------------------------------------------------------- options and sizes
def resolve_options(opts: dict | None, kind: str) -> dict:
    opts = opts or {}
    method = opts.get("method", "ai")
    if method not in ("ai", "classic"):
        raise UpscaleError("method must be 'ai' or 'classic'")
    scale, target = opts.get("scale"), opts.get("target")
    if target:
        target = int(target)
        if not 64 <= target <= 16384:
            raise UpscaleError("Target size is out of range")
        scale = None
    else:
        scale = float(scale or 2)
        if not 1.1 <= scale <= MAX_FACTOR:
            raise UpscaleError(f"Scale must be between 1.1 and {MAX_FACTOR:g}")
    fmt = opts.get("format") or settings.get("upscale.format")
    if kind == "image" and fmt not in ("png", "jpg", "webp"):
        raise UpscaleError("Output format must be png, jpg or webp")
    return {"method": method, "model": opts.get("model") or None, "scale": scale, "target": target,
            "sharpen": max(0, min(300, int(opts.get("sharpen", 60)))), "format": fmt}


def factor_for(w: int, h: int, o: dict) -> float:
    f = (o["target"] / max(w, h)) if o["target"] else o["scale"]
    if f <= 1.001:
        raise UpscaleError(f"This is already {w}×{h}, which is at or above the requested size. Nothing to upscale.")
    if f > MAX_FACTOR:
        raise UpscaleError(f"That would be a {f:.1f}x enlargement; the limit is {MAX_FACTOR:g}x. Choose a smaller target.")
    return f


def lanczos(rgb: np.ndarray, size: tuple[int, int], sharpen: int = 0) -> np.ndarray:
    im = Image.fromarray(rgb).resize(size, Image.LANCZOS)
    if sharpen:
        im = im.filter(ImageFilter.UnsharpMask(radius=1.2, percent=sharpen, threshold=2))
    return np.asarray(im)


def enlarge(rgb: np.ndarray, size: tuple[int, int], o: dict, eng: TiledEngine | None, progress=None, cancelled=None) -> np.ndarray:
    tw, th = size
    if o["method"] == "classic" or eng is None:
        return lanczos(rgb, size, o["sharpen"])
    cur = rgb
    tile, overlap = settings.get("upscale.tile"), settings.get("upscale.tile_overlap")
    while cur.shape[1] < tw * 0.999 or cur.shape[0] < th * 0.999:
        nxt = (cur.shape[1] * eng.scale, cur.shape[0] * eng.scale)
        if nxt[0] * nxt[1] > settings.get("upscale.max_output_mp") * 1e6 * 6:
            raise UpscaleError("The intermediate image would be too large for memory; choose a smaller scale or lower the tile size.")
        cur = eng.upscale(cur, tile, overlap, progress, cancelled)
    if (cur.shape[1], cur.shape[0]) != (tw, th):
        cur = lanczos(cur, (tw, th))
    return cur


# ----------------------------------------------------------------------------- images
def _encode(im: Image.Image, fmt: str) -> tuple[bytes, str]:
    buf = io.BytesIO()
    if fmt == "jpg":
        if im.mode == "RGBA":
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.getchannel("A"))
            im = bg
        im.convert("RGB").save(buf, "JPEG", quality=settings.get("upscale.jpg_quality"), subsampling=0, optimize=True)
    elif fmt == "webp":
        im.save(buf, "WEBP", quality=settings.get("upscale.jpg_quality"), method=4)
    else:
        im.save(buf, "PNG", compress_level=settings.get("output.png_compress"))
    return buf.getvalue(), fmt


def upscale_asset(a: dict, o: dict, eng: TiledEngine | None, progress=None, cancelled=None) -> int:
    src = config.resolve(a["original_path"])
    if not src or not src.is_file():
        raise UpscaleError("The original image file is missing")
    try:
        with Image.open(src) as im:
            im.load()
            im = ImageOps.exif_transpose(im)
            has_alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
            rgba = im.convert("RGBA") if has_alpha else None
            rgb = np.asarray(im.convert("RGB"))
    except Image.DecompressionBombError:
        raise UpscaleError("The image is too large to process safely") from None
    except UpscaleError:
        raise
    except Exception:
        raise UpscaleError("The original file could not be read as an image") from None
    h, w = rgb.shape[:2]
    f = factor_for(w, h, o)
    tw, th = round(w * f), round(h * f)
    cap = settings.get("upscale.max_output_mp")
    if tw * th > cap * 1e6:
        raise UpscaleError(f"The result would be {tw}×{th} ({tw * th / 1e6:.0f} MP); the limit is {cap} MP (Settings > Upscaling).")
    out = enlarge(rgb, (tw, th), o, eng, progress, cancelled)
    result = Image.fromarray(out)
    if rgba is not None:
        alpha = rgba.getchannel("A").resize((tw, th), Image.LANCZOS)
        result = result.convert("RGBA")
        result.putalpha(alpha)
    fmt = "png" if rgba is not None and o["format"] == "jpg" else o["format"]
    data, _ = _encode(result, fmt)
    del out, result, rgb
    label = f"{f:g}x" if not o["target"] else f"{tw}px"
    asset, dup = asset_manager.create_asset(a["project_id"], data, name=f"{a['name']}-{label}", origin="upscale",
                                            source_page_url=a.get("source_page_url"))
    if not dup:
        tags = sorted(set(asset_manager._tags_for([asset["id"]])[asset["id"]]) | {"upscaled"})
        asset_manager.set_tags(asset["id"], tags)
    gc.collect()
    return asset["id"]


def handle_upscale_images(ctx: JobContext) -> None:
    ids: list[int] = ctx.payload["asset_ids"]
    o = ctx.payload["options"]
    done = set(ctx.result.get("done", []))
    todo = [i for i in ids if str(i) not in done]
    ctx.set_total(len(ids))
    ctx.result["output_dir"] = "originals"
    eng = None
    if o["method"] == "ai":
        ctx.current("Loading upscaling model...")
        try:
            eng = engine.ensure_loaded(o["model"])
        except Exception as e:
            msg = str(e) or type(e).__name__
            if not isinstance(e, UpscaleError):
                log.exception("Upscaler load failed")
            for aid in todo:
                ctx.item_failed(str(aid), msg)
            return
    last = [0.0]
    for aid in todo:
        ctx.check_cancel()
        a = db.row("SELECT * FROM assets WHERE id=?", (aid,))
        if not a or not a["original_path"]:
            ctx.item_failed(str(aid), "The image was deleted")
            continue
        label = f"{a['name']} ({ctx.done + ctx.failed + 1}/{ctx.total})"
        ctx.current(label)

        def progress(frac: float, label=label) -> None:
            now = time.monotonic()
            if now - last[0] > 0.7:
                last[0] = now
                with ctx.lock:
                    ctx.flush(progress=round(min(0.995, (ctx.done + ctx.failed + frac) / max(1, ctx.total)), 4),
                              current_item=f"{label} - {int(frac * 100)}%")
        try:
            new_id = upscale_asset(a, o, eng, progress, ctx.cancelled)
            ctx.item_done(str(aid), new_id)
        except JobCancelled:
            raise
        except Exception as e:
            msg = str(e) or type(e).__name__
            if not isinstance(e, (UpscaleError, asset_manager.AssetError)):
                log.exception("Upscaling asset %s failed", aid)
                msg = f"Unexpected error: {type(e).__name__}: {msg}"
            ctx.item_failed(str(aid), msg)
        _changed("assets")


def submit_images(asset_ids: list[int], options: dict | None, project_id: int | None) -> int:
    ids = list(dict.fromkeys(asset_ids))
    if not ids:
        raise UpscaleError("No images selected")
    o = resolve_options(options, "image")
    q = ",".join("?" * len(ids))
    found = db.rows(f"SELECT id, project_id FROM assets WHERE id IN ({q})", ids)
    if len(found) != len(ids):
        raise UpscaleError("Some of the selected images no longer exist")
    if o["method"] == "ai":
        engine.resolve(o["model"])
    title = "Upscale" + (f" {len(ids)} images" if len(ids) > 1 else " image")
    return manager.submit("upscale_image", {"asset_ids": ids, "options": o}, project_id=project_id or found[0]["project_id"],
                          title=title, total=len(ids))


# ----------------------------------------------------------------------------- videos
def _video_encoder_args(crf: int, has_audio: bool) -> list[str]:
    a = ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    return a + (["-c:a", "aac", "-b:a", "192k"] if has_audio else [])


def _upscale_video_classic(src: Path, dst: Path, info: dict, size: tuple[int, int], o: dict, on_progress, cancelled) -> int:
    ow, oh = size
    vf = f"scale={ow}:{oh}:flags=lanczos" + (f",unsharp=5:5:{min(o['sharpen'], 300) / 100:.2f}:5:5:0.0" if o["sharpen"] else "")
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", "-i", str(src), "-vf", vf]
    if info["has_audio"]:
        cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
    cmd += _video_encoder_args(settings.get("upscale.video_crf"), info["has_audio"]) + [str(dst)]
    err = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, **popen_kwargs())
    frames = 0
    try:
        for line in proc.stdout:
            if cancelled():
                raise JobCancelled()
            if line.startswith("frame="):
                frames = int(line.split("=")[1] or 0)
            m = re.match(r"out_time_(?:us|ms)=(\d+)", line)
            if m and info["duration"]:
                on_progress(min(0.99, int(m.group(1)) / 1e6 / info["duration"]), 0.0)
        proc.wait(timeout=600)
    except BaseException:
        proc.kill()
        dst.unlink(missing_ok=True)
        raise
    if proc.returncode != 0:
        dst.unlink(missing_ok=True)
        raise UpscaleError(f"Encoding failed: {_tail(err)[-400:]}")
    return frames


def _upscale_video_ai(src: Path, dst: Path, info: dict, size: tuple[int, int], o: dict, eng: TiledEngine, on_progress, cancelled) -> int:
    ow, oh = size
    sw, sh = info["width"], info["height"]
    fps = info["fps"]
    est = int(info["duration"] * fps) if info["duration"] else None
    ff = ffmpeg_exe()
    dec_cmd = [ff, "-v", "error", "-nostdin", "-i", str(src), "-an", "-sn", "-vf", f"fps={fps_arg(fps)}", "-pix_fmt", "rgb24",
               "-f", "rawvideo", "-"]
    enc_cmd = [ff, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ow}x{oh}",
               "-framerate", fps_arg(fps), "-i", "-"]
    if info["has_audio"]:
        enc_cmd += ["-i", str(src), "-map", "0:v:0", "-map", "1:a:0?"]
    enc_cmd += _video_encoder_args(settings.get("upscale.video_crf"), info["has_audio"]) + [str(dst)]
    in_bytes = sw * sh * 3
    dec_err, enc_err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    dec = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=dec_err, stdin=subprocess.DEVNULL, bufsize=in_bytes * 2, **popen_kwargs())
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=enc_err, **popen_kwargs())
    stop = threading.Event()
    q_in: queue.Queue = queue.Queue(maxsize=4)
    q_out: queue.Queue = queue.Queue(maxsize=4)
    problems: list[str] = []

    def reader() -> None:
        try:
            while not stop.is_set():
                buf = dec.stdout.read(in_bytes)
                if len(buf) < in_bytes or not _put(q_in, buf, stop):
                    break
        except Exception as e:                                   # noqa: BLE001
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

    tr, tw_ = threading.Thread(target=reader, daemon=True), threading.Thread(target=writer, daemon=True)
    tr.start()
    tw_.start()
    n, t0, last = 0, time.perf_counter(), 0.0
    failure: BaseException | None = None
    try:
        while True:
            buf = _get(q_in, stop)
            if buf is None:
                break
            if cancelled():
                raise JobCancelled()
            if problems:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            up = enlarge(frame, (ow, oh), o, eng, None, cancelled)
            if not _put(q_out, up.tobytes(), stop):
                break
            n += 1
            now = time.perf_counter()
            if now - last > 0.5:
                last = now
                on_progress(min(0.99, n / est) if est else 0.0, n / max(0.001, now - t0))
        _put(q_out, None, stop)
        tw_.join(timeout=3600)
        enc.wait(timeout=600)
        dec.wait(timeout=30)
    except BaseException as e:                                   # noqa: BLE001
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
        tr.join(timeout=5)
        tw_.join(timeout=5)
    if failure is not None:
        dst.unlink(missing_ok=True)
        if isinstance(failure, subprocess.TimeoutExpired):
            raise UpscaleError("Encoding timed out") from None
        raise failure
    if n == 0:
        dst.unlink(missing_ok=True)
        raise UpscaleError("No frames could be decoded from this video" + (f": {_tail(dec_err)[-300:]}" if _tail(dec_err) else ""))
    if problems or enc.returncode not in (0, None):
        dst.unlink(missing_ok=True)
        raise UpscaleError(f"Encoding failed: {(_tail(enc_err) or '; '.join(problems) or 'ffmpeg failed')[-400:]}")
    return n


def upscale_video(v: dict, o: dict, eng: TiledEngine | None, on_progress, cancelled) -> tuple[Path, dict]:
    src = config.resolve(v["original_path"])
    if not src or not src.is_file():
        raise UpscaleError("The original video file is missing")
    info = probe_media(src)
    f = factor_for(info["width"], info["height"], o)
    ow, oh = _even(info["width"] * f), _even(info["height"] * f)
    limit = settings.get("upscale.video_max_side")
    if max(ow, oh) > limit:
        raise UpscaleError(f"The result would be {ow}×{oh}; the limit is {limit}px on the long side (Settings > Upscaling).")
    config.VIDEO_TMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = config.VIDEO_TMP_DIR / f"up_{v['id']}_{int(time.time())}.mp4"
    t0 = time.perf_counter()
    if o["method"] == "classic" or eng is None:
        frames = _upscale_video_classic(src, tmp, info, (ow, oh), o, on_progress, cancelled)
    else:
        frames = _upscale_video_ai(src, tmp, info, (ow, oh), o, eng, on_progress, cancelled)
    return tmp, {"width": ow, "height": oh, "factor": f, "frames": frames, "seconds": time.perf_counter() - t0}


def handle_upscale_videos(ctx: JobContext) -> None:
    ids: list[int] = ctx.payload["video_ids"]
    o = ctx.payload["options"]
    done = set(ctx.result.get("done", []))
    todo = [i for i in ids if str(i) not in done]
    ctx.set_total(len(ids))
    ctx.result["output_dir"] = "videos"
    eng = None
    if o["method"] == "ai":
        ctx.current("Loading upscaling model...")
        try:
            eng = engine.ensure_loaded(o["model"])
        except Exception as e:
            msg = str(e) or type(e).__name__
            if not isinstance(e, UpscaleError):
                log.exception("Upscaler load failed")
            for vid in todo:
                ctx.item_failed(str(vid), msg)
            return
    for vid in todo:
        ctx.check_cancel()
        v = db.row("SELECT * FROM videos WHERE id=?", (vid,))
        if not v or not v["original_path"]:
            ctx.item_failed(str(vid), "The video was deleted")
            continue
        key = str(vid)
        row = db.row("SELECT id FROM videos WHERE job_id=? AND item_key=?", (ctx.id, key))
        label_n = f"{v['name']} ({ctx.done + ctx.failed + 1}/{ctx.total})"
        if row:
            new_id = row["id"]
            db.update("videos", new_id, status="downloading", processing_progress=0, error_message=None)
        else:
            new_id = db.run(
                "INSERT INTO videos(project_id,job_id,item_key,name,title,origin,source_page_url,extractor,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (v["project_id"], ctx.id, key, f"{v['name']}-upscaled"[:100], f"{v['title'] or v['name']} (upscaled)"[:300], "upscale",
                 v["source_page_url"], "Upscaled", "downloading", db.now()))
        _changed("videos")
        ctx.current(label_n)
        state = {"t": 0.0, "pub": 0.0}

        def on_progress(frac: float, fps: float, new_id=new_id, label=label_n) -> None:
            now = time.monotonic()
            if now - state["t"] < 1.0:
                return
            state["t"] = now
            db.update("videos", new_id, processing_progress=round(frac, 4))
            slow = "" if (o["method"] == "classic" or "CUDA" in str(eng.provider if eng else "")) else " (CPU: very slow)"
            with ctx.lock:
                ctx.flush(progress=round(min(0.995, (ctx.done + ctx.failed + frac) / max(1, ctx.total)), 4),
                          current_item=f"{label} - {int(frac * 100)}%" + (f" at {fps:.1f} fps" if fps else "") + slow)
            if now - state["pub"] > 3:
                state["pub"] = now
                _changed("videos")
        try:
            tmp, res = upscale_video(v, o, eng, on_progress, ctx.cancelled)
            facts = _finish_original(new_id, v["project_id"], tmp, asset_manager.slugify(f"{v['name']}-upscaled", 80))
            db.update("videos", new_id, status="ready", progress=1.0, processing_progress=0, error_message=None, **facts)
            with ctx.lock:
                ctx.result.setdefault("videos", []).append(new_id)
            ctx.item_done(key)
        except JobCancelled:
            db.run("UPDATE videos SET status='failed', error_message='Cancelled' WHERE id=?", (new_id,))
            _changed("videos")
            raise
        except Exception as e:
            msg = str(e) or type(e).__name__
            if not isinstance(e, (UpscaleError, VideoError)):
                log.exception("Video upscaling failed for %s", vid)
                msg = f"Unexpected error: {type(e).__name__}: {msg}"
            db.run("UPDATE videos SET status='failed', error_message=? WHERE id=?", (msg[:500], new_id))
            ctx.item_failed(key, msg)
        _changed("videos")


def submit_videos(video_ids: list[int], options: dict | None, project_id: int | None) -> int:
    ids = list(dict.fromkeys(video_ids))
    if not ids:
        raise UpscaleError("No videos selected")
    o = resolve_options(options, "video")
    q = ",".join("?" * len(ids))
    found = db.rows(f"SELECT id, project_id, status FROM videos WHERE id IN ({q})", ids)
    if len(found) != len(ids):
        raise UpscaleError("Some of the selected videos no longer exist")
    if any(f["status"] != "ready" for f in found):
        raise UpscaleError("Wait until the video has finished downloading or processing")
    if o["method"] == "ai":
        engine.resolve(o["model"])
    title = "Upscale" + (f" {len(ids)} videos" if len(ids) > 1 else " video")
    return manager.submit("upscale_video", {"video_ids": ids, "options": o}, project_id=project_id or found[0]["project_id"],
                          title=title, total=len(ids))


def register() -> None:
    manager.register("upscale_image", "gpu", handle_upscale_images)
    manager.register("upscale_video", "gpu", handle_upscale_videos)