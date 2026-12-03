"""Pipeline self-test for video background removal. Run through VIDEO_TEST.bat and send the printed report if something fails."""
import platform
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
LOG = ROOT / "video_selftest.log"
LOG.write_text("", encoding="utf-8")


def say(msg: str = "") -> None:
    print(msg, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


say(f"ImageForge video self-test | Python {sys.version.split()[0]} | {platform.platform()}")
try:
    from app import config, db
    config.ensure_dirs()
    db.migrate()
    from app.services import background_removal as bgr, video, video_tools
except Exception:
    say("FAIL  could not load the app code:\n" + traceback.format_exc())
    sys.exit(1)

failures = 0

# 1 ---------------------------------------------------------------- components
caps = video_tools.capabilities()
say(f"\n[1] Components\n    ffmpeg : {caps['ffmpeg'] or 'MISSING - ' + str(caps['ffmpeg_error'])}\n    yt-dlp : {caps['yt_dlp'] or 'MISSING'}")
say(f"    encoders: {caps['formats']}")
if not caps["ffmpeg"]:
    say("FAIL  ffmpeg missing. Run START_HERE.bat again (needs internet once).")
    sys.exit(1)

# 2 ---------------------------------------------------------------- model
say("\n[2] Model")
try:
    from PIL import Image
    t0 = time.perf_counter()
    eng = bgr.manager.ensure_loaded()
    info = bgr.manager.info
    say(f"    loaded {info.get('model')} on {info.get('provider')} in {time.perf_counter() - t0:.1f} s")
    if info.get("warning"):
        say("    WARNING: " + info["warning"])
    im = Image.new("RGB", (1280, 720), (90, 120, 160))
    eng.predict(im)
    t0 = time.perf_counter()
    for _ in range(5):
        eng.predict(im)
    ms = (time.perf_counter() - t0) / 5 * 1000
    say(f"    one frame takes about {ms:.0f} ms  =>  roughly {1000 / ms:.1f} frames per second for the model alone")
except Exception:
    say("FAIL  model could not run:\n" + traceback.format_exc())
    sys.exit(1)

# 3 ---------------------------------------------------------------- test clip
say("\n[3] Making a 3 second test clip")
work = config.CACHE_DIR / "selftest"
shutil.rmtree(work, ignore_errors=True)
work.mkdir(parents=True, exist_ok=True)
clip = work / "clip.mp4"
ff = video_tools.ffmpeg_exe()
r = subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=s=1280x720:r=30:d=3", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip)], capture_output=True, text=True,
                   **video_tools.popen_kwargs())
if r.returncode != 0 or not clip.exists():
    say("FAIL  ffmpeg could not create a clip:\n" + r.stderr[-800:])
    sys.exit(1)
say(f"    ok ({clip.stat().st_size // 1024} KB)")

# 4 ---------------------------------------------------------------- every output format
say("\n[4] Background removal in each output format")
row = {"id": 0, "project_id": 0, "name": "selftest", "original_path": config.rel(clip)}
import numpy as np
for fmt in video.FORMATS:
    try:
        t0 = time.perf_counter()
        res = video.process_video(row, {"format": fmt, "max_side": 1280}, lambda f, fps: None, lambda: False)
        out = config.resolve(res["path"])
        chk = video_tools.probe_media(out)
        extra = ""
        if fmt in ("webm_alpha", "mov_alpha"):
            cmd = [ff, "-v", "error"] + (["-c:v", "libvpx-vp9"] if out.suffix == ".webm" else []) + [
                "-i", str(out), "-vf", "select=eq(n\\,30)", "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-"]
            raw = subprocess.run(cmd, capture_output=True, **video_tools.popen_kwargs()).stdout
            a = np.frombuffer(raw, np.uint8).reshape(chk["height"], chk["width"], 4)[..., 3]
            extra = f" | alpha min {a.min()} max {a.max()}"
        say(f"    PASS  {fmt:11} {res['frames']} frames, {res['fps']:.1f} fps, {out.stat().st_size // 1024} KB, "
            f"audio={'yes' if chk['has_audio'] else 'no'}{extra}")
    except Exception as e:
        failures += 1
        say(f"    FAIL  {fmt:11} {type(e).__name__}: {e}")
        say(traceback.format_exc()[-1500:])

shutil.rmtree(work, ignore_errors=True)
shutil.rmtree(config.VIDEO_PROCESSED_DIR / "0", ignore_errors=True)
say("\nRESULT: " + ("all formats work. This only tests the pipeline, not how well the model cuts out a person." if not failures
                    else f"{failures} format(s) failed. Please send video_selftest.log (in the ImageForge folder)."))
