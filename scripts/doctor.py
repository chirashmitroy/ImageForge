"""Startup health check. Prints what works, what does not, and the exact fix. Exit code 1 only for problems that stop the app."""
import base64
import importlib
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
TINY_MODEL = base64.b64decode("CAg6kgEKNAoFaW5wdXQSAW0iClJlZHVjZU1lYW4qCwoEYXhlc0ABoAEHKg8KCGtlZXBkaW1zGAGgAQIKFAoBbRIGb3V0cHV0IgdTaWdtb2lkEgF0Wh8KBWlucHV0EhYKFAgBEhAKAggBCgIIAwoCCEAKAghAYiAKBm91dHB1dBIWChQIARIQCgIIAQoCCAEKAghACgIIQEIECgAQDQ==")
fatal = 0


def line(tag: str, msg: str) -> None:
    print(f"  [{tag:4}] {msg}", flush=True)


def ok(msg): line("OK", msg)
def warn(msg): line("WARN", msg)


def fail(msg):
    global fatal
    fatal += 1
    line("FAIL", msg)


print("ImageForge health check")
v = sys.version_info
if v < (3, 10):
    fail(f"Python {v.major}.{v.minor} is too old. Install Python 3.11 or 3.12 from python.org.")
elif v >= (3, 14):
    warn(f"Python {v.major}.{v.minor} is very new; some packages may not have versions for it yet. Python 3.12 is the safest.")
else:
    ok(f"Python {v.major}.{v.minor}.{v.micro}")

missing = []
for mod, pkg in (("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("PIL", "Pillow"), ("numpy", "numpy"), ("bs4", "beautifulsoup4"),
                 ("requests", "requests"), ("onnxruntime", "onnxruntime-gpu"), ("yt_dlp", "yt-dlp"), ("imageio_ffmpeg", "imageio-ffmpeg"),
                 ("multipart", "python-multipart")):
    try:
        importlib.import_module(mod)
    except Exception as e:
        missing.append(pkg)
        fail(f"package '{pkg}' is not working ({type(e).__name__}: {str(e)[:120]})")
if not missing:
    ok("all required packages load")
else:
    print("        Fix: delete the file  venv\\.imageforge_ready_v3  and start again (it reinstalls everything).")

# --- GPU
has_nvidia = False
try:
    r = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                       capture_output=True, text=True, timeout=15)
    if r.returncode == 0 and r.stdout.strip():
        has_nvidia = True
        ok("NVIDIA GPU: " + r.stdout.strip().splitlines()[0])
except Exception:
    pass
if "onnxruntime" not in missing:
    import onnxruntime as ort
    try:
        from app.services import background_removal as bgr
        bgr.preload_gpu_libraries()
    except Exception:
        pass
    provs = ort.get_available_providers()
    if has_nvidia:
        if "CUDAExecutionProvider" not in provs:
            warn("onnxruntime has no GPU support installed, so everything would run on the CPU (very slow for video).")
            print("        Fix: close this, delete  venv\\.imageforge_ready_v3  and run START_HERE.bat again (it installs the GPU build).")
        else:
            try:
                so = ort.SessionOptions(); so.log_severity_level = 3
                sess = ort.InferenceSession(TINY_MODEL, so, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
                if sess.get_providers()[0] == "CUDAExecutionProvider":
                    ok("GPU acceleration works (CUDA)")
                else:
                    warn("The GPU build is installed but CUDA could not start, so the CPU will be used (slow).")
                    print("        Usual causes: outdated NVIDIA driver (update it from nvidia.com) or Visual C++ runtime missing")
                    print("        (install 'Microsoft Visual C++ Redistributable 2015-2022 x64'). Then run CHECK_GPU.bat.")
            except Exception as e:
                warn(f"GPU test failed: {str(e)[:160]}")
    else:
        ok("No NVIDIA GPU detected: running on the CPU (works, but video will be slow)")

# --- database / folders
try:
    from app import config, db
    config.ensure_dirs()
    db.migrate()
    ok("data folder ready: " + str(config.DATA_DIR))
except Exception as e:
    fail(f"cannot prepare the data folder or database: {e}")

# --- model
try:
    from app.services import background_removal as bgr
    f = bgr.find_model_file()
    if f:
        ok(f"background-removal model: {f.name} ({f.stat().st_size // 1048576} MB)")
    else:
        warn("no background-removal model yet. Download the BRIA RMBG-2.0 ONNX file (free Hugging Face account, accept BRIA's terms),")
        print("        save it as   models\\bria-rmbg-2.0.onnx   inside the ImageForge folder. Downloading and viewing work without it.")
except Exception as e:
    warn(str(e))

# --- ffmpeg
try:
    from app.services import video_tools
    caps = video_tools.capabilities()
    if caps["ffmpeg"]:
        bad = [k for k, vv in caps["formats"].items() if not vv]
        ok("ffmpeg ready" + (f" (cannot encode: {', '.join(bad)})" if bad else ""))
    else:
        fail("ffmpeg missing: " + str(caps["ffmpeg_error"]))
except Exception as e:
    warn(f"video check skipped: {e}")

# --- frontend, disk, port
if (ROOT / "frontend" / "dist" / "index.html").exists():
    ok("web interface present")
else:
    fail("frontend\\dist is missing. Extract the whole zip again (do not skip the frontend folder).")
try:
    free = shutil.disk_usage(ROOT).free // (1024 ** 3)
    (ok if free >= 5 else warn)(f"{free} GB free on this drive" + ("" if free >= 5 else " (videos need space; free some up)"))
except Exception:
    pass
port = int(os.environ.get("IMAGEFORGE_PORT", "8000"))
with socket.socket() as s:
    s.settimeout(0.5)
    if s.connect_ex(("127.0.0.1", port)) == 0:
        fail(f"port {port} is already in use. ImageForge may already be running (open http://127.0.0.1:{port}), or close the other program.")
    else:
        ok(f"port {port} is free")
print()
sys.exit(1 if fatal else 0)
