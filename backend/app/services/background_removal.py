"""Local background removal. The model is loaded once and reused for every job.

Two engines:
  native - runs the BRIA RMBG-2.0 ONNX file directly with onnxruntime (fast, no extra dependencies)
  rembg  - any rembg model session (BRIA RMBG-1.4 'bria-rmbg', BiRefNet, ISNet, U2Net...)
"""
from __future__ import annotations

import gc
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .. import config, settings

log = logging.getLogger(__name__)

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class ModelError(Exception):
    """User-presentable model/setup problem."""


_preloaded = False


def preload_gpu_libraries() -> None:
    """Make onnxruntime find CUDA/cuDNN that came from the pip 'nvidia-*' wheels (or a system install). Safe to call repeatedly."""
    global _preloaded
    if _preloaded:
        return
    _preloaded = True
    try:
        import onnxruntime as ort
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
    except Exception as e:                      # never block startup; the provider check reports the real state
        log.info("GPU library preload skipped: %s", e)


def available_providers() -> list[str]:
    try:
        import onnxruntime as ort
        return list(ort.get_available_providers())
    except ImportError:
        return []


def find_model_file() -> Path | None:
    custom = settings.get("ai.model_path")
    if custom:
        p = Path(custom).expanduser()
        if not p.is_file():
            raise ModelError(f"The configured model file does not exist: {p}")
        return p
    for folder in (config.MODELS_DIR, Path.home() / ".u2net"):
        if folder.is_dir():
            hits = sorted(f for f in folder.glob("*.onnx") if "rmbg" in f.name.lower() or "bria" in f.name.lower())
            hits.sort(key=lambda f: ("2" not in f.name, f.name))      # prefer RMBG-2.0 over 1.4
            if hits:
                return hits[0]
    return None


def provider_list(requested: str, device_id: int) -> list:
    preload_gpu_libraries()
    avail = available_providers()
    if not avail:
        raise ModelError("onnxruntime is not installed. Run REPAIR.bat to reinstall the packages.")
    cuda = "CUDAExecutionProvider" in avail
    if requested == "cuda" and not cuda:
        raise ModelError("CUDA was requested but this onnxruntime build has no CUDAExecutionProvider. "
                         "Install onnxruntime-gpu (with CUDA 12 + cuDNN 9) or choose 'auto'/'cpu' in Settings > GPU.")
    providers: list = []
    if requested in ("auto", "cuda") and cuda:
        providers.append(("CUDAExecutionProvider", {"device_id": device_id, "arena_extend_strategy": "kSameAsRequested",
                                                    "cudnn_conv_algo_search": "HEURISTIC"}))
    providers.append("CPUExecutionProvider")
    return providers


class NativeBria:
    def __init__(self, path: Path, providers: list):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(str(path), sess_options=so, providers=providers)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.h = shape[2] if isinstance(shape[2], int) else 1024
        self.w = shape[3] if isinstance(shape[3], int) else 1024
        self.dtype = np.float16 if "float16" in inp.type else np.float32
        legacy = any(t in path.name.lower() for t in ("1.4", "1-4", "1_4"))      # RMBG-1.4 used mean .5 / std 1
        self.mean = np.array([0.5] * 3, dtype=np.float32) if legacy else IMAGENET_MEAN
        self.std = np.array([1.0] * 3, dtype=np.float32) if legacy else IMAGENET_STD
        self.run_lock = threading.Lock()

    @property
    def active_provider(self) -> str:
        return self.sess.get_providers()[0]

    def predict(self, im: Image.Image) -> Image.Image:
        w, h = im.size
        x = np.asarray(im.convert("RGB").resize((self.w, self.h), Image.BILINEAR), dtype=np.float32) / 255.0
        x = ((x - self.mean) / self.std).transpose(2, 0, 1)[None].astype(self.dtype)
        with self.run_lock:
            out = self.sess.run(None, {self.input_name: x})[-1]
        m = np.squeeze(out).astype(np.float32)
        if m.ndim != 2:
            raise ModelError(f"Unexpected model output shape {out.shape}")
        if m.min() < -0.01 or m.max() > 1.01:      # raw logits -> probabilities
            m = 1.0 / (1.0 + np.exp(-m))
        mask = Image.fromarray((np.clip(m, 0, 1) * 255).astype(np.uint8), "L")
        return mask.resize((w, h), Image.BICUBIC)


class RembgEngine:
    def __init__(self, model_name: str, providers: list):
        try:
            from rembg import new_session
        except ImportError:
            raise ModelError("The rembg engine needs the rembg package: pip install rembg") from None
        self.session = new_session(model_name, providers=providers)
        self.run_lock = threading.Lock()

    @property
    def active_provider(self) -> str:
        return self.session.inner_session.get_providers()[0]

    def predict(self, im: Image.Image) -> Image.Image:
        from rembg import remove
        with self.run_lock:
            mask = remove(im.convert("RGB"), session=self.session, only_mask=True)
        return mask.convert("L")


class ModelManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: NativeBria | RembgEngine | None = None
        self._info: dict = {}
        self._key: tuple | None = None

    def _wanted(self) -> tuple[str, str, str, int]:
        engine = settings.get("ai.engine")
        model_file = None
        if engine in ("auto", "native"):
            model_file = find_model_file()
            if engine == "native" and not model_file:
                raise ModelError("No BRIA ONNX model found. Put bria-rmbg-2.0.onnx in the models folder "
                                 "or set its path in Settings > AI Models.")
        if engine == "auto":
            engine = "native" if model_file else "rembg"
        name = str(model_file) if engine == "native" else settings.get("ai.rembg_model")
        return engine, name, settings.get("gpu.provider"), settings.get("gpu.device_id")

    def ensure_loaded(self):
        with self._lock:
            key = self._wanted()
            if self._engine is not None and key == self._key:
                return self._engine
            self._release()
            engine_name, name, requested, device = key
            t0 = time.perf_counter()
            providers = provider_list(requested, device)
            eng = NativeBria(Path(name), providers) if engine_name == "native" else RembgEngine(name, providers)
            actual = eng.active_provider
            warning = None
            if any(isinstance(p, tuple) for p in providers) and actual != "CUDAExecutionProvider":
                warning = ("CUDA was available but ONNX Runtime fell back to the CPU. This is usually a missing "
                           "CUDA 12 / cuDNN 9 library; see the README troubleshooting section.")
                if requested == "cuda":
                    raise ModelError(warning)
            eng.predict(Image.new("RGB", (256, 256), (128, 128, 128)))       # warm-up: compiles GPU kernels
            ms = int((time.perf_counter() - t0) * 1000)
            self._engine, self._key = eng, key
            self._info = {"engine": engine_name, "model": Path(name).name if engine_name == "native" else name,
                          "provider": actual, "warning": warning, "load_ms": ms}
            log.info("Model loaded: %s on %s in %d ms", self._info["model"], actual, ms)
            return eng

    def _release(self) -> None:
        self._engine = None
        self._key = None
        self._info = {}
        gc.collect()

    def unload(self) -> None:
        with self._lock:
            self._release()

    def status(self) -> dict:
        """Cheap status for the UI (never loads the model)."""
        out = {"loaded": self._engine is not None, "available_providers": available_providers(), **self._info}
        try:
            f = find_model_file()
            out["model_file"] = str(f) if f else None
        except ModelError as e:
            out["model_file"] = None
            out["problem"] = str(e)
        return out

    @property
    def info(self) -> dict:
        return dict(self._info)


manager = ModelManager()
settings.on_change(lambda keys: None if not any(k.startswith(("ai.", "gpu.")) for k in keys) else manager.unload())


def process_file(src: Path, dst: Path) -> dict:
    """Remove the background from src and write a transparent PNG to dst. Original colors and size are preserved."""
    eng = manager.ensure_loaded()
    t0 = time.perf_counter()
    try:
        with Image.open(src) as im:
            im.load()
            im = ImageOps.exif_transpose(im)
    except Image.DecompressionBombError:
        raise ModelError("Image is too large to process safely") from None
    except Exception:
        raise ModelError("The original file could not be read as an image") from None
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        rgba = im.convert("RGBA")
        rgb = Image.new("RGB", rgba.size, (255, 255, 255))
        rgb.paste(rgba, mask=rgba.split()[3])
        del rgba
    else:
        rgb = im.convert("RGB")
    del im
    w, h = rgb.size
    side = settings.get("bg.max_input_side")
    small = rgb
    if side and max(w, h) > side:
        k = side / max(w, h)
        small = rgb.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
    mask = eng.predict(small)
    if small is not rgb:
        del small
    if mask.size != (w, h):
        mask = mask.resize((w, h), Image.BICUBIC)
    if settings.get("bg.clean_alpha"):
        a = np.asarray(mask)
        a = np.where(a < 8, 0, np.where(a > 247, 255, a)).astype(np.uint8)
        mask = Image.fromarray(a, "L")
    lo, hi = mask.getextrema()
    rgb.putalpha(mask)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    rgb.save(tmp, format="PNG", compress_level=settings.get("output.png_compress"))
    del rgb, mask
    with Image.open(tmp) as chk:                    # validate before replacing anything
        if chk.mode != "RGBA" or chk.size != (w, h):
            tmp.unlink(missing_ok=True)
            raise ModelError("Output validation failed (expected an RGBA image of the original size)")
    os.replace(tmp, dst)
    gc.collect()
    note = None
    if lo == 255:
        note = "No background was detected (the whole image was kept)."
    elif hi == 0:
        note = "Everything was removed; the model found no foreground."
    return {"width": w, "height": h, "ms": int((time.perf_counter() - t0) * 1000),
            "provider": manager.info.get("provider"), "model": manager.info.get("model"), "note": note}
