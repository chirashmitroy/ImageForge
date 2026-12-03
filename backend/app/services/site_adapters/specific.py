"""Site-specific adapters. Upgrades are only *guesses* - each one is verified by downloading it."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse

from .base import RawCandidate, SiteAdapter


class PinterestAdapter(SiteAdapter):
    name = "pinterest"
    PIN_RE = re.compile(r"https://i\.pinimg\.com/[^\"'\s\\<>]+", re.I)
    ORIG_RE = re.compile(r"\"orig\"\s*:\s*\{[^}]*?\"url\"\s*:\s*\"(https:[^\"]+)\"", re.I)
    SIZE_SEG = re.compile(r"^/(?:\d+x\d*(?:_RS)?|\d+x\d+)/")

    def matches_page(self, page_url: str) -> bool:
        host = (urlparse(page_url).hostname or "").lower()
        return "pinterest." in host or host.endswith("pin.it")

    def matches_image(self, image_url: str) -> bool:
        return (urlparse(image_url).hostname or "") == "i.pinimg.com"

    def discover(self, soup, text: str, base_url: str) -> list[RawCandidate]:
        out = []
        for m in self.ORIG_RE.finditer(text):
            out.append(RawCandidate(m.group(1).replace("\\/", "/"), "json", "Pinterest original (embedded data)", prior=10))
        seen = set()
        for m in self.PIN_RE.finditer(text):
            u = m.group(0).replace("\\/", "/").rstrip("\\")
            if u not in seen:
                seen.add(u)
                out.append(RawCandidate(u, "json", "Pinterest image URL", prior=2))
        return out

    def upgrade(self, image_url: str) -> list[str]:
        p = urlparse(image_url)
        if p.hostname != "i.pinimg.com" or p.path.startswith("/originals/"):
            return []
        new_path = self.SIZE_SEG.sub("/originals/", p.path, count=1)
        return [p._replace(path=new_path, query="").geturl()] if new_path != p.path else []


class ShopifyAdapter(SiteAdapter):
    name = "shopify"
    SUFFIX = re.compile(r"_(?:\d+x\d*|\d*x\d+|pico|icon|thumb|small|compact|medium|large|grande|master)(?=\.\w+$)", re.I)

    def matches_image(self, image_url: str) -> bool:
        p = urlparse(image_url)
        return "cdn.shopify.com" in (p.hostname or "") or "/cdn/shop/" in p.path

    def upgrade(self, image_url: str) -> list[str]:
        p = urlparse(image_url)
        path = self.SUFFIX.sub("", p.path)
        q = [(k, v) for k, v in parse_qsl(p.query) if k.lower() not in ("width", "height", "crop")]
        new = p._replace(path=path, query=urlencode(q)).geturl()
        return [new] if new != image_url else []


class WordPressAdapter(SiteAdapter):
    name = "wordpress"
    SUFFIX = re.compile(r"-\d{2,5}x\d{2,5}(?=\.\w+$)")

    def matches_image(self, image_url: str) -> bool:
        return "/wp-content/" in image_url

    def upgrade(self, image_url: str) -> list[str]:
        p = urlparse(image_url)
        path = self.SUFFIX.sub("", p.path)
        return [p._replace(path=path, query="").geturl()] if path != p.path else []


class AmazonAdapter(SiteAdapter):
    name = "amazon-images"
    MOD = re.compile(r"\._[A-Za-z0-9,_-]+_(?=\.\w+$)")

    def matches_image(self, image_url: str) -> bool:
        return "media-amazon.com" in (urlparse(image_url).hostname or "")

    def upgrade(self, image_url: str) -> list[str]:
        new = self.MOD.sub("", image_url)
        return [new] if new != image_url else []


class WikimediaAdapter(SiteAdapter):
    name = "wikimedia"
    THUMB = re.compile(r"^/(wikipedia/[^/]+|wikipedia/commons)/thumb/([0-9a-f]/[0-9a-f]{2}/[^/]+)/[^/]+$")

    def matches_image(self, image_url: str) -> bool:
        return (urlparse(image_url).hostname or "") == "upload.wikimedia.org"

    def upgrade(self, image_url: str) -> list[str]:
        p = urlparse(image_url)
        m = self.THUMB.match(p.path)
        return [p._replace(path=f"/{m.group(1)}/{m.group(2)}", query="").geturl()] if m else []


class TwitterMediaAdapter(SiteAdapter):
    name = "twitter-media"

    def matches_image(self, image_url: str) -> bool:
        return (urlparse(image_url).hostname or "") == "pbs.twimg.com"

    def upgrade(self, image_url: str) -> list[str]:
        p = urlparse(image_url)
        q = dict(parse_qsl(p.query))
        if q.get("name") == "orig":
            return []
        q["name"] = "orig"
        return [p._replace(query=urlencode(q)).geturl()]
