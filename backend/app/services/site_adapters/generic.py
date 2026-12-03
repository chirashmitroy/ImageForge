"""Default extractor: works on any page using standard markup, metadata and embedded JSON."""
from __future__ import annotations

import html as htmllib
import json
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

from .base import RawCandidate, SiteAdapter

IMG_EXT_RE = r"(?:jpe?g|png|webp|avif|gif|bmp|tiff?)"
JSON_URL_RE = re.compile(r"https?:(?:\\?/){2}[^\"'\s<>\\]+?\." + IMG_EXT_RE + r"(?:\?[^\"'\s<>\\]*)?", re.I)
CSS_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
SRCSET_RE = re.compile(r"(\S+)(?:\s+([\d.]+)([wx]))?\s*(?:,|$)")
LAZY_ATTRS = ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-url", "data-image",
              "data-hi-res-src", "data-zoom-image", "data-large_image", "data-full-url", "data-orig-file",
              "data-large-file", "data-full", "data-src-large", "data-img-src")
LOGO_RE = re.compile(r"(?:^|[-_/.\s])(logo|icon|sprite|avatar|favicon|badge|emoji|placeholder|spacer|blank|pixel)(?:$|[-_/.\s\d])", re.I)
SKIP_URL_RE = re.compile(r"\.svg(?:$|\?)|(?:^|/)(?:spacer|blank|pixel|tracking)\b|1x1\.|/emoji/", re.I)
IMG_URL_RE = re.compile(r"\." + IMG_EXT_RE + r"(?:$|\?)", re.I)
SOURCE_PRIORITY = ["direct", "jsonld", "og", "twitter", "link", "picture", "srcset", "img", "json", "style", "upgrade"]


def normalize(u: str | None, base: str) -> str | None:
    if not u:
        return None
    u = htmllib.unescape(u.strip()).replace("\\/", "/").replace("\\u002F", "/").replace("\\u0026", "&")
    if not u or u.startswith(("data:", "blob:", "javascript:", "about:", "#")):
        return None
    try:
        u = urljoin(base, u)
        p = urlparse(u)
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    return p._replace(fragment="").geturl()


def parse_srcset(value: str) -> list[tuple[str, int | None]]:
    out = []
    for m in SRCSET_RE.finditer(value or ""):
        url = m.group(1).rstrip(",")
        if not url:
            continue
        width = int(float(m.group(2))) if m.group(3) == "w" and m.group(2) else None
        out.append((url, width))
    return out


def _int(v) -> int | None:
    try:
        n = int(float(str(v).strip().rstrip("px")))
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


class GenericAdapter(SiteAdapter):
    name = "generic"

    # -- discovery ---------------------------------------------------------------------------------
    def discover(self, soup, text: str, base_url: str) -> list[RawCandidate]:
        base = base_url
        tag = soup.find("base", href=True)
        if tag:
            base = urljoin(base_url, tag["href"])
        found: list[RawCandidate] = []

        def add(url, source_type, method, prior=0.0, w=None, h=None, flags=(), alt=""):
            n = normalize(url, base)
            if not n or SKIP_URL_RE.search(n):
                return
            c = RawCandidate(n, source_type, method, w, h, prior, set(flags), alt)
            if LOGO_RE.search(urlparse(n).path) or LOGO_RE.search(alt or ""):
                c.flags.add("logo")
            found.append(c)

        # metadata
        for m in soup.find_all("meta"):
            key = (m.get("property") or m.get("name") or m.get("itemprop") or "").lower()
            val = m.get("content")
            if not val:
                continue
            if key in ("og:image", "og:image:url", "og:image:secure_url"):
                add(val, "og", "Open Graph image", 8)
            elif key in ("twitter:image", "twitter:image:src"):
                add(val, "twitter", "Twitter card image", 7)
            elif key == "image":
                add(val, "og", "itemprop image", 6)
        for l in soup.find_all("link"):
            rel = " ".join(l.get("rel") or []).lower()
            if "image_src" in rel and l.get("href"):
                add(l["href"], "link", "link rel=image_src", 6)
            elif "preload" in rel and (l.get("as") or "").lower() == "image":
                for u, w in parse_srcset(l.get("imagesrcset") or ""):
                    add(u, "link", "preloaded image", 3, w)
                if l.get("href"):
                    add(l["href"], "link", "preloaded image", 3)

        # structured data
        for s in soup.find_all("script", type=re.compile("ld\\+json", re.I)):
            try:
                self._walk_jsonld(json.loads(s.string or s.get_text() or ""), add)
            except (ValueError, TypeError):
                continue

        # picture/source
        for pic in soup.find_all("picture"):
            for src in pic.find_all("source"):
                for u, w in parse_srcset(src.get("srcset") or src.get("data-srcset") or ""):
                    add(u, "picture", "<picture> source", 2, w, flags=self._ctx(pic))

        # <img> (including lazy-loaded attributes)
        for img in soup.find_all("img"):
            self._img(img, add)
        for ns in soup.find_all("noscript"):
            try:
                from bs4 import BeautifulSoup
                inner = BeautifulSoup(ns.decode_contents(), "html.parser")
            except Exception:
                continue
            for img in inner.find_all("img"):
                self._img(img, add)

        # inline CSS backgrounds
        for el in soup.find_all(style=True):
            for m in CSS_URL_RE.finditer(el["style"]):
                if IMG_URL_RE.search(m.group(1)):
                    add(m.group(1), "style", "CSS background", 0, flags=self._ctx(el))

        # embedded JSON blobs (Next.js, Nuxt, app state...)
        count = 0
        for s in soup.find_all("script"):
            if (s.get("type") or "").lower() in ("application/ld+json",) or s.get("src"):
                continue
            blob = s.string or s.get_text() or ""
            if len(blob) < 40:
                continue
            for m in JSON_URL_RE.finditer(blob):
                add(m.group(0), "json", "embedded JSON", 0)
                count += 1
                if count >= 150:
                    break
        return found

    def _ctx(self, el) -> set[str]:
        flags = set()
        if el.find_parent(["header", "footer", "nav", "aside"]):
            flags.add("chrome")
        if el.find_parent(["main", "article"]):
            flags.add("main")
        return flags

    def _img(self, img, add) -> None:
        flags = self._ctx(img)
        alt = " ".join(filter(None, [img.get("alt"), " ".join(img.get("class") or []), img.get("id")]))
        w, h = _int(img.get("width")), _int(img.get("height"))
        link = img.find_parent("a", href=True)
        if link and IMG_URL_RE.search(link["href"]):
            add(link["href"], "img", "linked full-size image", 6, flags=flags | {"linked_full"}, alt=alt)
        srcsets = [img.get("srcset"), img.get("data-srcset"), img.get("data-lazy-srcset")]
        for ss in srcsets:
            for u, sw in parse_srcset(ss or ""):
                add(u, "srcset", "srcset", 2, sw, flags=flags, alt=alt)
        for attr in ("src", *LAZY_ATTRS):
            v = img.get(attr)
            if v and not v.startswith("data:"):
                add(v, "img", "<img> tag" if attr == "src" else f"lazy attribute {attr}", 1 if attr == "src" else 2,
                    w, h, flags=flags, alt=alt)

    def _walk_jsonld(self, node, add) -> None:
        if isinstance(node, list):
            for n in node:
                self._walk_jsonld(n, add)
        elif isinstance(node, dict):
            for key in ("image", "thumbnailUrl", "contentUrl", "primaryImageOfPage", "photo", "logo"):
                v = node.get(key)
                if v is None:
                    continue
                prior = 6 if key != "logo" else -10
                for item in (v if isinstance(v, list) else [v]):
                    if isinstance(item, str):
                        add(item, "jsonld", f"structured data ({key})", prior)
                    elif isinstance(item, dict):
                        u = item.get("url") or item.get("contentUrl")
                        if isinstance(u, str):
                            add(u, "jsonld", f"structured data ({key})", prior, _int(item.get("width")), _int(item.get("height")))
            for v in node.values():
                if isinstance(v, (dict, list)):
                    self._walk_jsonld(v, add)

    # -- upgrades ----------------------------------------------------------------------------------
    SIZE_PARAMS = {"w", "h", "width", "height", "resize", "maxwidth", "maxheight", "max_w", "max_h", "fit", "dpr"}

    def matches_image(self, image_url: str) -> bool:
        return True

    def upgrade(self, image_url: str) -> list[str]:
        p = urlparse(image_url)
        if not p.query:
            return []
        pairs = parse_qsl(p.query, keep_blank_values=True)
        kept = [(k, v) for k, v in pairs if k.lower() not in self.SIZE_PARAMS]
        if len(kept) == len(pairs):
            return []
        return [p._replace(query=urlencode(kept)).geturl()]
