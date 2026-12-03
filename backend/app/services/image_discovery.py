"""Fetch a page and turn it into a de-duplicated, capped list of candidate image URLs."""
from __future__ import annotations

import logging
import posixpath
from contextlib import closing
from dataclasses import dataclass, field
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .. import safenet, settings
from .site_adapters import RawCandidate, SOURCE_PRIORITY, page_adapters, upgrade_urls
from .site_adapters.generic import normalize

log = logging.getLogger(__name__)


@dataclass
class PageResult:
    final_url: str
    title: str
    candidates: list[RawCandidate] = field(default_factory=list)
    adapters: list[str] = field(default_factory=list)
    direct: bool = False


def _soup(content: bytes | str) -> BeautifulSoup:
    try:
        return BeautifulSoup(content, "lxml")
    except Exception:
        return BeautifulSoup(content, "html.parser")


def parse_html(content: bytes | str, final_url: str) -> PageResult:
    soup = _soup(content)
    text = content.decode("utf-8", "ignore") if isinstance(content, bytes) else content
    title = ""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = og["content"].strip()
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()
    result = PageResult(final_url, title[:200])
    for adapter in page_adapters(final_url):
        try:
            result.candidates += adapter.discover(soup, text, final_url)
            result.adapters.append(adapter.name)
        except Exception:
            log.exception("Adapter %s failed on %s", adapter.name, final_url)
    return result


def fetch_page(url: str) -> PageResult:
    max_bytes = settings.get("extraction.max_page_mb") * 1024 * 1024
    r, final = safenet.open_url(url, accept="text/html,application/xhtml+xml,image/*;q=0.8,*/*;q=0.5")
    with closing(r):
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype.startswith("image/"):
            name = posixpath.basename(urlparse(final).path) or final
            return PageResult(final, name, [RawCandidate(final, "direct", "Direct image link", prior=20)],
                              ["direct"], direct=True)
        if ctype and not any(t in ctype for t in ("html", "xml", "text/plain")):
            raise safenet.FetchError(f"This URL is not a web page or image ({ctype})")
        body = safenet.read_limited(r, max_bytes)

    result = parse_html(body, final)
    mode = settings.get("extraction.render_js")
    if mode == "always" or (mode == "fallback" and len(result.candidates) < 2):
        try:
            from . import browser
            rendered = browser.render(final)
            r2 = parse_html(rendered, final)
            result.candidates += r2.candidates
            result.title = result.title or r2.title
            result.adapters.append("browser")
        except ImportError:
            if mode == "always":
                raise safenet.FetchError("JavaScript rendering needs Playwright: pip install playwright && playwright install chromium")
        except Exception as e:
            log.warning("Browser rendering failed for %s: %s", final, e)
    return result


def _merge(cands: list[RawCandidate]) -> list[RawCandidate]:
    """One entry per URL, keeping the strongest signals from every sighting."""
    by_url: dict[str, RawCandidate] = {}
    for c in cands:
        cur = by_url.get(c.url)
        if cur is None:
            by_url[c.url] = c
            continue
        cur.prior = max(cur.prior, c.prior)
        cur.flags |= c.flags
        cur.hint_w = max(filter(None, [cur.hint_w, c.hint_w]), default=None)
        cur.hint_h = max(filter(None, [cur.hint_h, c.hint_h]), default=None)
        if SOURCE_PRIORITY.index(c.source_type) < SOURCE_PRIORITY.index(cur.source_type):
            cur.source_type, cur.method = c.source_type, c.method
    return list(by_url.values())


def build_candidates(page: PageResult) -> list[RawCandidate]:
    """Merge, add upgrade variants, then keep the most promising `max_candidates`."""
    cap = settings.get("extraction.max_candidates")
    cands = _merge(page.candidates)
    # Most promising first so the cap cuts the least useful ones.
    cands.sort(key=lambda c: (-(c.prior + (6 if "main" in c.flags else 0) - (8 if "chrome" in c.flags else 0)
                                - (10 if "logo" in c.flags else 0)),
                              -(c.hint_w or 0)))
    base = cands[: max(cap - cap // 3, 1)]
    out = list(base)
    seen = {c.url for c in cands}
    if settings.get("extraction.try_upgrades"):
        for c in base:
            for variant, adapter in upgrade_urls(c.url):
                v = normalize(variant, page.final_url)
                if v and v not in seen:
                    seen.add(v)
                    out.append(RawCandidate(v, "upgrade", f"{adapter} higher-resolution variant",
                                            prior=c.prior, flags=set(c.flags), alt=c.alt, upgraded_from=c.url))
    # Fill remaining slots with the rest of the originals.
    for c in cands[len(base):]:
        if len(out) >= cap + cap // 2:
            break
        out.append(c)
    return out[: cap + cap // 2]
