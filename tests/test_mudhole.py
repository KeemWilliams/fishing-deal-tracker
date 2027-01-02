"""Mud Hole (rod-building supplies). The fixture is invented products.json in
Shopify's shape; no network."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import yaml

from fpt.adapters._shared import FALLBACK_ALLOWED_HOSTS
from fpt.adapters.registry import get_adapter
from fpt.core.models import FetchResponse, PageType, ResponseOutcome

ROOT = Path(__file__).resolve().parents[1]
HOST = "mudhole.com"


def test_config_fallback_and_migration_agree():
    config = yaml.safe_load((ROOT / "config" / "retailers.yaml").read_text(encoding="utf-8"))
    entry = next(r for r in config["retailers"] if r["slug"] == "mudhole")
    adapter = get_adapter("mudhole")

    assert entry["enabled"] is True and entry["stealth_approved"] is False
    assert entry["allowed_hosts"] == [HOST] and FALLBACK_ALLOWED_HOSTS["mudhole"] == {HOST}
    assert entry["base_url"] == adapter.base_url == f"https://{HOST}"
    assert entry["policy"]["min_delay_s"] >= 10
    assert adapter.discovery_url() == f"https://{HOST}/collections/clearance/products.json"
    seed = (ROOT / "db" / "migrations" / "027_seed_mudhole.up.sql").read_text(encoding="utf-8")
    assert f"'{adapter.discovery_url()}', 'other'" in seed


def test_collection_parses_every_product():
    adapter = get_adapter("mudhole")
    task = SimpleNamespace(id=1, url=adapter.discovery_url(),
                           page_type=PageType.CLEARANCE_LISTING, params={})
    request = adapter.build_request(task)
    result = adapter.parse(FetchResponse(
        request=request, status=200, final_url=request.url, headers={},
        body=(ROOT / "tests" / "fixtures" / "mudhole" / "collection.json").read_bytes(),
        elapsed_ms=1, fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT",
        snapshot_ref="fixture"))

    assert result.outcome == ResponseOutcome.OK
    assert len(result.listings) == len(result.discovered) == 8
    assert all(l.url.startswith(f"https://{HOST}/products/") for l in result.listings)
