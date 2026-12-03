"""Verify that the background-removal model loads and which execution provider it really uses."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from PIL import Image  # noqa: E402

from app import config, db, settings  # noqa: E402
from app.services import background_removal as bgr  # noqa: E402

config.ensure_dirs()
db.migrate()

print("onnxruntime providers :", bgr.available_providers() or "onnxruntime NOT installed")
try:
    print("model file            :", bgr.find_model_file() or "not found (looking in models\\ and ~/.u2net)")
    print("engine setting        :", settings.get("ai.engine"), "| provider setting:", settings.get("gpu.provider"))
    t0 = time.perf_counter()
    bgr.manager.ensure_loaded()
    info = bgr.manager.info
    print(f"loaded                : {info['model']} on {info['provider']} in {info['load_ms']} ms")
    if info.get("warning"):
        print("WARNING               :", info["warning"])
    img = Image.effect_noise((1024, 1024), 64).convert("RGB")
    t0 = time.perf_counter()
    for _ in range(5):
        bgr.manager.ensure_loaded().predict(img)
    print(f"1024x1024 inference   : {(time.perf_counter() - t0) / 5 * 1000:.0f} ms per image")
    print("OK" if info["provider"] == "CUDAExecutionProvider" else "Running on CPU (see README > Troubleshooting for CUDA).")
except bgr.ModelError as e:
    print("PROBLEM               :", e)
    sys.exit(1)
