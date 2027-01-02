"""Stores paused by their terms (config/retailers.yaml says why). To un-pause
one, set `enabled: true` there and remove its slug here."""

import yaml

from fpt.core import store_config

PAUSED_STORES = frozenset({"fishingonline", "thornebros", "mossycreek"})


def unpause(monkeypatch) -> None:
    """Treats the paused stores as switched on, for offline tests that replay
    their saved pages."""
    entries = yaml.safe_load(store_config.RETAILERS_CONFIG.read_text(encoding="utf-8"))["retailers"]
    stores = [r for r in entries if r.get("enabled") or r["slug"] in PAUSED_STORES]
    monkeypatch.setattr(store_config, "enabled_stores", lambda: stores)
