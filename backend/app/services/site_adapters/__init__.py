"""Adapter registry. To add a site: create a SiteAdapter subclass and append it to SPECIFIC."""
from __future__ import annotations

from .base import RawCandidate, SiteAdapter
from .generic import GenericAdapter, SOURCE_PRIORITY
from .specific import (AmazonAdapter, PinterestAdapter, ShopifyAdapter, TwitterMediaAdapter, WikimediaAdapter,
                       WordPressAdapter)

GENERIC = GenericAdapter()
SPECIFIC: list[SiteAdapter] = [PinterestAdapter(), ShopifyAdapter(), WordPressAdapter(), AmazonAdapter(),
                               WikimediaAdapter(), TwitterMediaAdapter()]


def page_adapters(page_url: str) -> list[SiteAdapter]:
    """Adapters that add discovery rules for this page (generic always runs first)."""
    return [GENERIC] + [a for a in SPECIFIC if a.matches_page(page_url)]


def upgrade_urls(image_url: str) -> list[tuple[str, str]]:
    """(variant_url, adapter_name) pairs; the generic query-param rule is the last resort."""
    out: list[tuple[str, str]] = []
    for a in SPECIFIC:
        if a.matches_image(image_url):
            out += [(u, a.name) for u in a.upgrade(image_url)]
    if not out:
        out += [(u, GENERIC.name) for u in GENERIC.upgrade(image_url)]
    return out


__all__ = ["RawCandidate", "SiteAdapter", "SOURCE_PRIORITY", "page_adapters", "upgrade_urls"]
