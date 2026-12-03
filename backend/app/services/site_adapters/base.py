"""Adapter contract. Each site adapter is an independent module that can be dropped in and registered."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RawCandidate:
    """An image URL found on a page, before it has been downloaded or measured."""
    url: str
    source_type: str                 # og | twitter | jsonld | img | srcset | picture | link | json | style | direct | upgrade
    method: str                      # human readable: how it was found
    hint_w: int | None = None
    hint_h: int | None = None
    prior: float = 0.0               # ranking bonus from where/how it was found
    flags: set[str] = field(default_factory=set)   # main | chrome | linked_full | logo
    alt: str = ""
    upgraded_from: str | None = None


class SiteAdapter:
    """Override what you need. `discover` works on pages, `upgrade` on image URLs."""
    name = "base"

    def matches_page(self, page_url: str) -> bool:
        return False

    def matches_image(self, image_url: str) -> bool:
        return False

    def discover(self, soup, text: str, base_url: str) -> list[RawCandidate]:
        """Extra candidates found with site-specific rules."""
        return []

    def upgrade(self, image_url: str) -> list[str]:
        """Likely higher-resolution variants of image_url. Each is verified by a real download before use."""
        return []
