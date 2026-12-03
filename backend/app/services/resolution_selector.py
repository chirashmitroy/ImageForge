"""Measure candidates cheaply (header bytes only), rank them, de-duplicate and pick the best one."""
from __future__ import annotations

import hashlib
import io
import math
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field

from PIL import Image, ImageFile

from .. import safenet, settings
from .site_adapters import RawCandidate

ORIGINAL_HINT_RE = re.compile(r"(?:^|[/_.-])(orig|original|originals|full|master|raw|large|xlarge|hires|hi-res)(?:$|[/_.\-?])", re.I)
THUMB_HINT_RE = re.compile(r"(?:^|[/_.-])(thumb|thumbnail|small|tiny|mini|preview|sm|xs)(?:$|[/_.\-?\d])", re.I)
FORMAT_EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif", "BMP": "bmp", "TIFF": "tiff", "MPO": "jpg", "AVIF": "avif"}


@dataclass
class Probe:
    ok: bool
    width: int | None = None
    height: int | None = None
    fmt: str | None = None
    size: int | None = None
    head_hash: str | None = None
    error: str | None = None
    body: bytes | None = None      # set only when the whole file was read during the probe


def probe_image(url: str, referer: str) -> Probe:
    """Read at most `advanced.probe_kb` of the file and let Pillow parse dimensions from the header."""
    limit = settings.get("advanced.probe_kb") * 1024
    try:
        r, _ = safenet.open_url(url, referer=referer, accept="image/avif,image/webp,image/*,*/*;q=0.8")
    except safenet.FetchError as e:
        return Probe(False, error=str(e))
    with closing(r):
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype and not (ctype.startswith("image/") or ctype in ("application/octet-stream", "binary/octet-stream")):
            return Probe(False, error=f"Not an image ({ctype})")
        declared = r.headers.get("Content-Length")
        size = int(declared) if declared and declared.isdigit() else None
        if size is not None and size > settings.get("extraction.max_image_mb") * 1024 * 1024:
            return Probe(False, size=size, error="Larger than the image size limit")
        parser = ImageFile.Parser()
        parser_ok = True
        buf = bytearray()
        dims = None
        eof = True
        try:
            for chunk in r.iter_content(32768):
                buf += chunk
                if dims is None and parser_ok:
                    try:
                        parser.feed(chunk)
                        if parser.image is not None:
                            dims = (parser.image.width, parser.image.height, parser.image.format)
                    except Exception:
                        parser_ok = False      # fall back to Image.open on the buffered bytes below
                if len(buf) >= limit:
                    eof = False
                    break
        except Exception as e:
            return Probe(False, error=f"Download interrupted ({type(e).__name__})")
        if dims is None:
            try:
                with Image.open(io.BytesIO(bytes(buf))) as im:
                    dims = (im.width, im.height, im.format)
            except Exception:
                return Probe(False, size=size, error="Not a readable image")
        if eof:
            size = len(buf)
        return Probe(True, dims[0], dims[1], dims[2], size,
                     hashlib.md5(bytes(buf[:65536])).hexdigest(), body=bytes(buf) if eof else None)


@dataclass
class Ranked:
    raw: RawCandidate
    probe: Probe
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    dup_of: int | None = None      # index into the ranked list


def score_candidate(raw: RawCandidate, p: Probe, min_dim: int) -> tuple[float, list[str]]:
    """Resolution is the strongest factor, but source quality and sanity checks matter too."""
    if not p.ok or not p.width or not p.height:
        return -100.0, ["could not be verified"]
    reasons: list[str] = []
    px = p.width * p.height
    s = max(0.0, min(100.0, 25 * math.log10(max(px, 1) / 10_000)))
    reasons.append(f"{p.width}x{p.height} ({px / 1e6:.2f} MP)")
    if raw.prior:
        s += raw.prior
        reasons.append(f"{raw.method} ({raw.prior:+.0f})")
    if raw.source_type == "upgrade":
        reasons.append("verified larger variant")
    if ORIGINAL_HINT_RE.search(raw.url):
        s += 3
        reasons.append("URL suggests full size (+3, verified by real size)")
    if THUMB_HINT_RE.search(raw.url):
        s -= 6
        reasons.append("URL suggests thumbnail (-6)")
    if "main" in raw.flags:
        s += 5
        reasons.append("in main content (+5)")
    if "chrome" in raw.flags:
        s -= 15
        reasons.append("in header/footer/nav (-15)")
    if "logo" in raw.flags:
        s -= 25
        reasons.append("looks like a logo/icon (-25)")
    if "linked_full" in raw.flags:
        reasons.append("linked full-size image")
    ratio = p.width / p.height
    if ratio > 4 or ratio < 0.25:
        s -= 15
        reasons.append("extreme aspect ratio (-15)")
    if min(p.width, p.height) < min_dim:
        s -= 30
        reasons.append(f"smaller than {min_dim}px (-30)")
    if (p.fmt or "").upper() == "GIF":
        s -= 10
        reasons.append("GIF (-10)")
    if p.size:
        bpp = p.size * 8 / px
        if bpp < 0.25:
            s -= 5
            reasons.append("heavily compressed (-5)")
        if p.size < 5_000:
            s -= 10
            reasons.append("tiny file (-10)")
    return round(s, 2), reasons


def probe_and_rank(raws: list[RawCandidate], referer: str, should_stop=lambda: False) -> list[Ranked]:
    """Probe all candidates in parallel, score them, mark duplicates. Result is sorted best-first."""
    min_dim = settings.get("extraction.min_dimension")
    workers = settings.get("extraction.probe_concurrency")
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="probe") as pool:
        probes = list(pool.map(lambda c: Probe(False, error="Cancelled") if should_stop() else probe_image(c.url, referer), raws))
    ranked = []
    for raw, p in zip(raws, probes):
        s, reasons = score_candidate(raw, p, min_dim)
        ranked.append(Ranked(raw, p, s, reasons))
    ranked.sort(key=lambda r: (r.probe.ok, r.score), reverse=True)
    seen: dict[tuple, int] = {}
    for i, r in enumerate(ranked):
        if not r.probe.ok:
            continue
        key = (r.probe.width, r.probe.height, r.probe.head_hash, r.probe.size)
        if key in seen:
            r.dup_of = seen[key]
            r.reasons.append("duplicate of a higher-ranked candidate")
        else:
            seen[key] = i
    return ranked


def best_index(ranked: list[Ranked]) -> int | None:
    """Best non-duplicate, verified candidate; prefers ones that meet the minimum size."""
    min_dim = settings.get("extraction.min_dimension")
    ok = [(i, r) for i, r in enumerate(ranked) if r.probe.ok and r.dup_of is None]
    big = [(i, r) for i, r in ok if min(r.probe.width or 0, r.probe.height or 0) >= min_dim]
    pool = big or ok
    return max(pool, key=lambda t: t[1].score)[0] if pool else None
