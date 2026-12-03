"""Optional JavaScript rendering via Playwright (not installed by default)."""
from __future__ import annotations

from .. import safenet, settings


def render(url: str, timeout_ms: int = 20000) -> str:
    from playwright.sync_api import sync_playwright  # raises ImportError when not installed

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(user_agent=settings.get("extraction.user_agent"))
            page = ctx.new_page()

            def guard(route):
                try:
                    safenet.validate_url(route.request.url)
                    route.continue_()
                except safenet.FetchError:
                    route.abort()

            page.route("**/*", guard)
            page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            # Trigger lazy loaders once.
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(600)
            return page.content()
        finally:
            browser.close()


_MEDIA_TYPES = ("video/", "application/vnd.apple.mpegurl", "application/x-mpegurl", "application/dash+xml", "audio/mpegurl")
_MEDIA_URL_HINTS = (".m3u8", ".mpd", ".mp4", ".webm", ".mov", ".m4v")
_SEGMENT_HINTS = (".ts", ".m4s", ".aac", ".cmfv", ".cmfa")


def sniff_media(url: str, timeout_ms: int = 25000) -> list[dict]:
    """Open the page in a headless browser, try to start playback and record media/manifest requests.

    Returns [{"url":..., "mime":...}]; manifests (.m3u8/.mpd) are listed first because they cover every quality.
    """
    from playwright.sync_api import sync_playwright  # raises ImportError when not installed

    seen: dict[str, str] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        try:
            ctx = browser.new_context(user_agent=settings.get("extraction.user_agent"), viewport={"width": 1280, "height": 800})
            page = ctx.new_page()

            def guard(route):
                try:
                    safenet.validate_url(route.request.url)
                    route.continue_()
                except safenet.FetchError:
                    route.abort()

            page.route("**/*", guard)

            def on_response(resp):
                try:
                    u = resp.url
                    path = u.split("?")[0].lower()
                    if path.endswith(_SEGMENT_HINTS):
                        return
                    ctype = (resp.headers.get("content-type") or "").split(";")[0].lower()
                    if ctype.startswith(_MEDIA_TYPES) or path.endswith(_MEDIA_URL_HINTS):
                        if ctype.startswith("text/html") or ctype.startswith("image/"):
                            return
                        seen.setdefault(u, ctype)
                except Exception:
                    pass

            page.on("response", on_response)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            except Exception:
                pass
            page.wait_for_timeout(1500)
            # Try to start playback: <video>.play(), then common play buttons.
            try:
                page.evaluate("document.querySelectorAll('video').forEach(v => {v.muted = true; v.play().catch(() => {});})")
                for sel in ("button[aria-label*='lay' i]", ".vjs-big-play-button", ".ytp-large-play-button",
                            "[class*='play-button' i]", "[class*='playbutton' i]"):
                    try:
                        page.locator(sel).first.click(timeout=800)
                        break
                    except Exception:
                        continue
            except Exception:
                pass
            page.wait_for_timeout(6000)
            # <video> elements that already point at a real URL
            try:
                for src in page.evaluate("Array.from(document.querySelectorAll('video')).map(v => v.currentSrc || v.src)"):
                    if src and src.startswith("http"):
                        seen.setdefault(src, "video/*")
            except Exception:
                pass
        finally:
            browser.close()
    items = [{"url": u, "mime": m} for u, m in seen.items()]
    items.sort(key=lambda i: (0 if any(h in i["url"].lower().split("?")[0] for h in (".m3u8", ".mpd")) else 1))
    return items
