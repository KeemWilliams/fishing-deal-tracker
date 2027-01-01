"""The slug and key form of a name."""

from __future__ import annotations

import hashlib
import re

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug or "item"


# A product's slug names its export file. A collision suffix adds up to 7 more.
MAX_SLUG = 110
_DIGEST_LEN = 8


def product_slug(name: str, model_key: str) -> str:
    """The slug of a new product. A long one is cut at a word and ends in a
    hash of the whole, so it stays unique and the same input gives the same slug."""
    slug = slugify(f"{name}-{model_key}")
    if len(slug) <= MAX_SLUG:
        return slug
    keep = MAX_SLUG - _DIGEST_LEN - 1
    head = slug[: keep + 1]
    head = head.rsplit("-", 1)[0] if "-" in head else head[:keep]
    return f"{head}-{hashlib.sha256(slug.encode()).hexdigest()[:_DIGEST_LEN]}"
