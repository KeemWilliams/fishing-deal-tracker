"""Which stores are switched on: `enabled: true` in config/retailers.yaml,
whatever the database says. The export and the reference lookups both ask here."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

RETAILERS_CONFIG = Path(__file__).resolve().parents[2] / "config" / "retailers.yaml"


# Reference lookups ask once per offer, so the file is parsed once per version.
@lru_cache(maxsize=4)
def _load(path: Path, modified_ns: int) -> tuple[dict, ...]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return tuple(r for r in data.get("retailers") or [] if r.get("enabled"))


def enabled_stores() -> list[dict]:
    stores = list(_load(RETAILERS_CONFIG, RETAILERS_CONFIG.stat().st_mtime_ns))
    if not stores:
        raise RuntimeError("config/retailers.yaml lists no enabled store")
    return stores


def enabled_slugs() -> list[str]:
    return [store["slug"] for store in enabled_stores()]
