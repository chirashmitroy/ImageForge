"""Find the videos on a web page.

Order of attack (each step only runs when the previous one found nothing):
  1. yt-dlp      - understands ~1800 sites (YouTube, Vimeo, X, TikTok, Reddit, Instagram, Facebook, news sites...)
                   plus direct file / HLS (.m3u8) / DASH (.mpd) links.
  2. page scan   - <video>/<source> tags, og:video meta, JSON-LD, links and URLs hidden in scripts, embedded players.
  3. browser     - optional Playwright run that plays the page and records the media requests it makes.

It never bypasses DRM (Widevine/PlayReady/FairPlay) or paywalls; protected streams are reported as such.
"""
from __future__ import annotations

import hashlib
import html as htmllib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .. import safenet, settings
from . import browser
from .video_tools import VideoError, ffmpeg_exe, popen_kwargs

log = logging.getLogger(__name__)

MEDIA_EXT = re.compile(r"\.(mp4|webm|m4v|mov|m3u8|mpd|ogv|mkv)(?:$|[?#])", re.I)
MEDIA_URL = re.compile(r"""https?://[^\s"'<>\\)]+?\.(?:mp4|webm|m4v|mov|m3u8|mpd|ogv)(?:\?[^\s"'<>\\)]*)?""", re.I)
EMBED_HINTS = ("youtube", "youtu.be", "vimeo", "dailymotion", "player", "embed", "video", "stream", "wistia", "brightcove",
               "jwplatform", "jwplayer", "streamable", "twitch", "facebook.com/plugins", "tiktok", "bilibili", "rumble",
               "ok.ru", "vk.com", "kaltura", "vidyard", "loom.com", "twimg", "redd")
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def item_id(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8", "ignore")).hexdigest()[:10]


def clean_error(msg: str) -> str:
    msg = ANSI.sub("", str(msg)).strip()
    msg = re.sub(r"^(ERROR:\s*)?(\[[^\]]+\]\s*[^:]*:\s*)?", "", msg)
    return msg[:400]


# ----------------------------------------------------------------------------- yt-dlp
class _QuietLogger:
    """Keeps yt-dlp's own console output out of the terminal (errors are surfaced through exceptions)."""

    def debug(self, msg):
        log.debug("yt-dlp: %s", msg)

    def info(self, msg):
        log.debug("yt-dlp: %s", msg)

    def warning(self, msg):
        log.debug("yt-dlp warning: %s", msg)

    def error(self, msg):
        log.debug("yt-dlp error: %s", msg)


def ydl_base_opts() -> dict:
    opts = {"logger": _QuietLogger(), "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
            "socket_timeout": settings.get("extraction.timeout"), "retries": 2, "fragment_retries": 3,
            "http_headers": {"User-Agent": settings.get("extraction.user_agent")},
            "color": "never", "no_color": True}
    browser_name = settings.get("video.cookies_browser")
    if browser_name != "none":
        opts["cookiesfrombrowser"] = (browser_name,)
    return opts


def _import_ydl():
    try:
        import yt_dlp
        return yt_dlp
    except ImportError:
        raise VideoError("The video downloader (yt-dlp) is not installed. Close the app and run START_HERE.bat again.") from None


def _thumb_of(info: dict) -> str | None:
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    return thumbs[-1]["url"] if thumbs else None


def _size_of(fmt: dict | None) -> int | None:
    if not fmt:
        return None
    return fmt.get("filesize") or fmt.get("filesize_approx")


def item_from_info(info: dict, page_url: str, referer: str | None = None) -> dict:
    formats = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
    vfmts = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")]
    if not vfmts:
        vfmts = [f for f in formats if f.get("height")]
    if vfmts and all(f.get("has_drm") for f in vfmts):
        raise VideoError("This video is protected by DRM (Widevine/PlayReady/FairPlay). It cannot be downloaded.")
    heights = sorted({int(f["height"]) for f in vfmts if not f.get("has_drm")}, reverse=True)
    best = max(vfmts, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), default=None)
    audio_only = formats and not vfmts and any(f.get("acodec") not in (None, "none") for f in formats)
    size = _size_of(best)
    if best and best.get("acodec") in (None, "none"):
        aud = max((f for f in formats if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")),
                  key=lambda f: f.get("abr") or 0, default=None)
        if size and _size_of(aud):
            size += _size_of(aud)
    url = info.get("webpage_url") or info.get("original_url") or page_url
    return {
        "id": item_id(url),
        "kind": "ytdlp",
        "url": url,
        "page_url": page_url,
        "referer": referer,
        "title": (info.get("title") or "").strip() or "video",
        "uploader": info.get("uploader") or info.get("channel"),
        "thumbnail": _thumb_of(info),
        "duration": info.get("duration"),
        "width": (best or {}).get("width") or info.get("width"),
        "height": (best or {}).get("height") or info.get("height"),
        "heights": heights,
        "ext": info.get("ext"),
        "filesize": size,
        "extractor": info.get("extractor_key") or info.get("extractor"),
        "audio_only": bool(audio_only),
        "live": bool(info.get("is_live")),
    }


def ytdlp_probe(url: str, referer: str | None = None) -> list[dict]:
    """Items found by yt-dlp. Raises VideoError (with yt-dlp's explanation) when it finds nothing."""
    yt_dlp = _import_ydl()
    opts = ydl_base_opts()
    opts.update({"extract_flat": "in_playlist", "playlistend": 30, "skip_download": True})
    if referer:
        opts["http_headers"]["Referer"] = referer
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            info = ydl.sanitize_info(info) if info else None
    except yt_dlp.utils.DownloadError as e:
        raise VideoError(clean_error(e)) from None
    except VideoError:
        raise
    except Exception as e:
        log.exception("yt-dlp failed on %s", url)
        raise VideoError(f"{type(e).__name__}: {e}"[:300]) from None
    if not info:
        raise VideoError("Nothing was found")
    if info.get("_type") in ("playlist", "multi_video") or info.get("entries"):
        out = []
        for e in info.get("entries") or []:
            if not isinstance(e, dict):
                continue
            eurl = e.get("webpage_url") or e.get("url")
            if not eurl or not str(eurl).startswith("http"):
                continue
            if e.get("formats"):
                try:
                    out.append(item_from_info(e, url, referer))
                    continue
                except VideoError:
                    pass
            out.append({"id": item_id(eurl), "kind": "ytdlp", "url": eurl, "page_url": url, "referer": referer,
                        "title": (e.get("title") or "").strip() or eurl, "thumbnail": _thumb_of(e),
                        "duration": e.get("duration"), "width": None, "height": None, "heights": [],
                        "ext": None, "filesize": None, "extractor": e.get("ie_key") or info.get("extractor_key"),
                        "uploader": e.get("uploader") or e.get("channel"), "audio_only": False, "live": False})
        if not out:
            raise VideoError("The playlist is empty or its videos are not accessible")
        return out
    return [item_from_info(info, url, referer)]


# ----------------------------------------------------------------------------- page scan
def _abs(base: str, ref: str | None) -> str | None:
    if not ref:
        return None
    ref = htmllib.unescape(ref.strip().replace("\\/", "/"))
    if not ref or ref.startswith(("blob:", "data:", "javascript:", "about:")):
        return None
    try:
        u = urljoin(base, ref)
    except ValueError:
        return None
    return u if u.startswith(("http://", "https://")) else None


def scan_html(html: str, base: str) -> tuple[list[dict], list[str], str, str | None]:
    """Returns (direct media entries, embed urls, page title, poster)."""
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")
    title = ""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = og["content"].strip()
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()
    poster = None
    ogi = soup.find("meta", attrs={"property": "og:image"})
    if ogi and ogi.get("content"):
        poster = _abs(base, ogi["content"])

    found: dict[str, dict] = {}

    def add(u: str | None, how: str, poster_: str | None = None, mime: str | None = None) -> None:
        u = _abs(base, u)
        if not u:
            return
        key = u.split("#")[0]
        if key not in found:
            found[key] = {"url": key, "how": how, "poster": _abs(base, poster_) or poster, "mime": mime}

    for v in soup.find_all("video"):
        vp = v.get("poster")
        for attr in ("src", "data-src", "data-video-src", "data-mp4"):
            add(v.get(attr), "video tag", vp)
        for s in v.find_all("source"):
            add(s.get("src") or s.get("data-src"), "video tag", vp, s.get("type"))
    for s in soup.find_all("source"):
        t = (s.get("type") or "").lower()
        if t.startswith("video/") or "mpegurl" in t or "dash" in t:
            add(s.get("src"), "source tag", None, t)
    for prop in ("og:video", "og:video:url", "og:video:secure_url", "twitter:player:stream", "og:audio"):
        for m in soup.find_all("meta", attrs={"property": prop}) + soup.find_all("meta", attrs={"name": prop}):
            c = m.get("content")
            if c and (MEDIA_EXT.search(c) or prop.startswith(("og:video", "twitter:player:stream"))):
                add(c, "meta tag")
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if str(d.get("@type", "")).lower() == "videoobject":
                    add(d.get("contentUrl"), "structured data", (d.get("thumbnailUrl") if isinstance(d.get("thumbnailUrl"), str) else None))
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
            elif isinstance(d, list):
                stack.extend(d)
    for a in soup.find_all("a", href=True):
        if MEDIA_EXT.search(a["href"]):
            add(a["href"], "link")
    text = html.replace("\\/", "/")
    for m in MEDIA_URL.finditer(text):
        add(m.group(0), "page source")

    embeds: list[str] = []
    for f in soup.find_all("iframe"):
        src = _abs(base, f.get("src") or f.get("data-src"))
        if src and any(h in src.lower() for h in EMBED_HINTS) and src not in embeds:
            embeds.append(src)
    return list(found.values()), embeds, title[:200], poster


def _probe_url_with_ffmpeg(url: str, referer: str | None) -> dict | None:
    """Reads width/height/duration of a remote media URL (headers only for most files)."""
    import subprocess
    from .video_tools import _DUR, _FPS, _SIZE
    headers = f"User-Agent: {settings.get('extraction.user_agent')}\r\n" + (f"Referer: {referer}\r\n" if referer else "")
    try:
        r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-headers", headers, "-i", url], capture_output=True, text=True,
                           errors="replace", timeout=25, **popen_kwargs())
    except Exception:
        return None
    vline = next((ln for ln in r.stderr.splitlines() if "Video:" in ln), None)
    if not vline:
        return None
    m = _SIZE.search(vline.split("Video:", 1)[1])
    d = _DUR.search(r.stderr)
    return {"width": int(m.group(1)) if m else None, "height": int(m.group(2)) if m else None,
            "duration": (int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))) if d else None}


def _enrich_direct(entry: dict, page_url: str, page_title: str) -> dict | None:
    """Turn a raw media URL into a UI item; returns None for things that are not really media."""
    url = entry["url"]
    kind = "hls" if re.search(r"\.m3u8(?:$|[?#])", url, re.I) else ("dash" if re.search(r"\.mpd(?:$|[?#])", url, re.I) else "direct")
    size, ctype, final = None, entry.get("mime") or "", url
    try:
        r, final = safenet.open_url(url, referer=page_url, accept="*/*")
        with closing(r):
            ctype = (r.headers.get("Content-Type") or ctype).split(";")[0].strip().lower()
            cl = r.headers.get("Content-Length")
            size = int(cl) if cl and cl.isdigit() else None
    except safenet.FetchError as e:
        log.debug("Skipping media URL %s: %s", url, e)
        return None
    if ctype.startswith(("text/html", "application/json", "image/")):
        return None
    if kind == "direct" and size is not None and size < 5_000:
        return None
    info = {"width": None, "height": None, "duration": None}
    heights: list[int] = []
    try:
        yt_items = ytdlp_probe(url, page_url) if kind in ("hls", "dash") else []
        if yt_items:
            heights = yt_items[0].get("heights") or []
            info = {k: yt_items[0].get(k) for k in ("width", "height", "duration")}
    except VideoError:
        pass
    if not info.get("height"):
        info = _probe_url_with_ffmpeg(final, page_url) or info
    path_name = urlparse(url).path.rsplit("/", 1)[-1]
    return {"id": item_id(url), "kind": kind, "url": url, "page_url": page_url, "referer": page_url,
            "title": page_title or path_name or "video", "thumbnail": entry.get("poster"),
            "duration": info.get("duration"), "width": info.get("width"), "height": info.get("height"),
            "heights": heights, "ext": (re.search(r"\.(\w{2,4})(?:$|[?#])", path_name) or [None, None])[1],
            "filesize": size, "extractor": str(entry.get("how") or "page").capitalize(), "uploader": None,
            "audio_only": False, "live": False}


def scan_page(url: str) -> dict:
    max_bytes = settings.get("extraction.max_page_mb") * 1024 * 1024
    r, final = safenet.open_url(url, accept="text/html,application/xhtml+xml,*/*;q=0.8")
    with closing(r):
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype.startswith("video/") or "mpegurl" in ctype:
            return {"final_url": final, "title": "", "entries": [{"url": final, "how": "direct link", "poster": None, "mime": ctype}],
                    "embeds": []}
        raw = safenet.read_limited(r, max_bytes)
        enc = r.encoding or "utf-8"
    html = raw.decode(enc, "replace")
    entries, embeds, title, _ = scan_html(html, final)
    return {"final_url": final, "title": title, "entries": entries, "embeds": embeds}


# ----------------------------------------------------------------------------- orchestration
def probe(url: str, deep: bool = False) -> dict:
    """Discover downloadable videos for one page/video URL."""
    url = safenet.validate_url(url)
    notes: list[str] = []
    ydl_error = None

    try:
        items = ytdlp_probe(url)
        for it in items:                      # generic extractor knows nothing about direct files: measure them
            if not it.get("height") and str(it.get("extractor", "")).lower() == "generic":
                info = _probe_url_with_ffmpeg(it["url"], None) or {}
                it.update({k: info.get(k) or it.get(k) for k in ("width", "height", "duration")})
                if it.get("height"):
                    it["heights"] = [it["height"]]
        return {"url": url, "final_url": url, "method": "yt-dlp", "items": items, "notes": notes}
    except VideoError as e:
        ydl_error = str(e)
        if "DRM" in ydl_error:
            raise
        log.info("yt-dlp found nothing at %s: %s", url, ydl_error)

    # --- page scan
    page_title, final = "", url
    items: list[dict] = []
    try:
        page = scan_page(url)
        final, page_title = page["final_url"], page["title"]
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="vprobe") as pool:
            futs = [pool.submit(_enrich_direct, e, final, page_title) for e in page["entries"][:24]]
            embed_futs = [pool.submit(_safe_ytdlp, em, final) for em in page["embeds"][:5]]
            items += [x for x in (f.result() for f in futs) if x]
            for f in embed_futs:
                items += f.result()
    except safenet.FetchError as e:
        notes.append(f"Page scan: {e}")

    # --- optional real browser
    if not items and deep:
        try:
            sniffed = browser.sniff_media(final, settings.get("extraction.timeout") * 1000 + 8000)
        except ImportError:
            notes.append("Deep scan needs Playwright: pip install playwright, then: playwright install chromium")
            sniffed = []
        except Exception as e:
            log.warning("Browser sniffing failed for %s: %s", final, e)
            first = (str(e).strip().splitlines() or [type(e).__name__])[0][:160]
            hint = " Run: playwright install chromium" if "xecutable" in str(e) else ""
            notes.append(f"Deep scan failed: {first}.{hint}")
            sniffed = []
        if sniffed:
            with ThreadPoolExecutor(max_workers=6, thread_name_prefix="vprobe") as pool:
                futs = [pool.submit(_enrich_direct, {**s, "how": "browser capture", "poster": None}, final, page_title) for s in sniffed[:20]]
                items += [x for x in (f.result() for f in futs) if x]
        if items:
            return {"url": url, "final_url": final, "method": "browser", "items": _dedupe(items), "notes": notes}

    if items:
        return {"url": url, "final_url": final, "method": "page", "items": _dedupe(items), "notes": notes}

    reason = ("No downloadable video was found on this page. Common causes: the video is DRM-protected (Netflix, Disney+, "
              "Prime Video...), it needs you to be signed in (see Settings > Video > sign-in cookies), or the player "
              "only loads it with JavaScript")
    reason += "." if deep else " (try 'Deep scan')."
    if ydl_error and "Unsupported URL" not in ydl_error:
        reason += f" Downloader said: {ydl_error}"
    if notes:
        reason += " " + " ".join(n.rstrip(".") + "." for n in notes)
    raise VideoError(reason)


def _safe_ytdlp(url: str, referer: str) -> list[dict]:
    try:
        return ytdlp_probe(url, referer)
    except VideoError:
        return []


def _dedupe(items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        out.append(it)
    out.sort(key=lambda i: (-(i.get("height") or 0), -(i.get("filesize") or 0)))
    return out
