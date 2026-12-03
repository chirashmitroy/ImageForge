"""ffmpeg helpers: locate the binary, read basic media facts, make thumbnails."""
from __future__ import annotations

import functools
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .. import settings

log = logging.getLogger(__name__)


class VideoError(Exception):
    """User-presentable video problem."""


def popen_kwargs() -> dict:
    # Never flash a console window on Windows.
    return {"creationflags": 0x08000000} if sys.platform.startswith("win") else {}


def ffmpeg_exe() -> str:
    custom = settings.get("video.ffmpeg_path")
    if custom:
        p = Path(custom).expanduser()
        if p.is_file():
            return str(p)
        raise VideoError(f"The configured ffmpeg file does not exist: {p}")
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise VideoError("ffmpeg was not found. Close the app and run START_HERE.bat again so it can install the video "
                     "components (or install ffmpeg and set its path in Settings > Video).")


@functools.lru_cache(maxsize=4)
def _encoders(exe: str) -> frozenset[str]:
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, errors="replace",
                             timeout=30, **popen_kwargs()).stdout
    except Exception:
        return frozenset()
    names = set()
    for line in out.splitlines():
        m = re.match(r"\s[VAS][\w.]{5}\s+(\S+)", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


def encoders() -> frozenset[str]:
    return _encoders(ffmpeg_exe())


def capabilities() -> dict:
    caps: dict = {"ffmpeg": None, "ffmpeg_error": None, "yt_dlp": None, "playwright": False, "formats": {}}
    try:
        exe = ffmpeg_exe()
        caps["ffmpeg"] = exe
        enc = _encoders(exe)
        caps["formats"] = {"webm_alpha": "libvpx-vp9" in enc, "mov_alpha": "prores_ks" in enc,
                           "mp4_color": "libx264" in enc, "mp4_matte": "libx264" in enc}
    except VideoError as e:
        caps["ffmpeg_error"] = str(e)
    try:
        import yt_dlp
        caps["yt_dlp"] = yt_dlp.version.__version__
    except Exception:
        pass
    try:
        import playwright  # noqa: F401
        caps["playwright"] = True
    except Exception:
        pass
    return caps


_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_SIZE = re.compile(r",\s*(\d{2,5})x(\d{2,5})")
_FPS = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_TBR = re.compile(r"(\d+(?:\.\d+)?)\s*tbr")
_ROT = re.compile(r"rotation of (-?\d+(?:\.\d+)?) degrees")
_NTSC = ((23.976, "24000/1001"), (29.97, "30000/1001"), (47.952, "48000/1001"), (59.94, "60000/1001"))


def probe_media(path: Path | str) -> dict:
    """Width/height (after rotation), duration, fps, audio presence, via `ffmpeg -i` (no ffprobe needed)."""
    try:
        r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                           errors="replace", timeout=60, **popen_kwargs())
    except subprocess.TimeoutExpired:
        raise VideoError("Reading the video timed out") from None
    text = r.stderr
    vline = next((ln for ln in text.splitlines() if "Video:" in ln and "attached pic" not in ln), None)
    if vline is None:
        raise VideoError("This file has no video stream (it may not be a video, or the download is incomplete)")
    m = _SIZE.search(vline.split("Video:", 1)[1])
    if not m:
        raise VideoError("Could not read the video size")
    w, h = int(m.group(1)), int(m.group(2))
    rot = _ROT.search(text)
    if rot and round(abs(float(rot.group(1)))) % 180 == 90:
        w, h = h, w
    fm = _FPS.search(vline) or _TBR.search(vline)
    fps = float(fm.group(1)) if fm else 25.0
    d = _DUR.search(text)
    duration = (int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))) if d else None
    return {"width": w, "height": h, "fps": fps, "duration": duration,
            "has_audio": any("Audio:" in ln for ln in text.splitlines()),
            "codec": vline.split("Video:", 1)[1].strip().split(" ")[0]}


def fps_arg(fps: float) -> str:
    for approx, frac in _NTSC:
        if abs(fps - approx) < 0.02:
            return frac
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def extract_frame(src: Path, dst: Path, at: float, size: int = 512) -> bool:
    """Save one frame of a video as an image (JPEG/PNG by extension). Returns False when it failed."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg_exe(), "-v", "error", "-y", "-ss", f"{max(0.0, at):.3f}", "-i", str(src), "-frames:v", "1",
           "-vf", f"scale='min({size},iw)':-2", str(dst)]
    try:
        subprocess.run(cmd, capture_output=True, timeout=60, **popen_kwargs())
    except Exception:
        return False
    return dst.is_file() and dst.stat().st_size > 0
