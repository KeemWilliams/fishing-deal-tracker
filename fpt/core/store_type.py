"""What a store says a product is when it gives no product type: Shopify tags,
or the folder a Sportsman's Warehouse product is filed under."""

from __future__ import annotations

import re
from typing import Iterable
from urllib.parse import urlsplit

# Only folders that hold one kind of thing. Anything else says nothing.
_SPORTSMANS_FOLDERS = {
    "hard-baits": "hard baits",
    "soft-baits": "soft baits",
    "fly-line": "fly line",
    "soft-tackle-boxes": "tackle box",
    "hard-tackle-boxes": "tackle box",
    "compartment-boxes": "tackle box",
    "fly-boxes": "tackle box",
}
_LURE_TAGS = ("freshwater_lure", "saltwater_lure")


def from_url(url: str | None) -> str:
    parts = urlsplit(url or "")
    if parts.hostname != "www.sportsmans.com":
        return ""
    segments = [s for s in parts.path.split("/") if s]
    if "p" not in segments:
        return ""
    folder = segments[: segments.index("p")][-2:-1]  # folder/product-name/p/code
    return _SPORTSMANS_FOLDERS.get(folder[0], "") if folder else ""


def from_tags(tags: Iterable[str]) -> str:
    """A product type from Shopify tags: Pure Fishing's `category:X`, Shimano's
    technology tags ending `_RD` (rod) or `_RL` (reel)."""
    for tag in tags:
        if tag.startswith("category:"):
            return tag.removeprefix("category:").replace("_", " ")
        if tag.startswith("tec_") and tag.endswith("_RD"):
            return "rods"
        if tag.startswith("tec_") and re.search(r"_RL(?:_|$)", tag):
            return "reels"
    return ""


def is_lure(tags: Iterable[str]) -> bool:
    """A lure tag does not say hard or soft, so the name is asked first."""
    return any(tag in _LURE_TAGS for tag in tags)
