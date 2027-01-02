"""The four clearance-collection stores added 2026-12-31. Fixtures are synthetic
products.json pages (same shape as Shopify's); no network."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from fpt.adapters._shared import FALLBACK_ALLOWED_HOSTS
from fpt.adapters.registry import get_adapter
from fpt.core.models import FetchResponse, PageType, ResponseOutcome
from tests._paused import PAUSED_STORES

ROOT = Path(__file__).resolve().parents[1]
STORES = {
    "fishermenssource": ("fishermenssource.com", "deals-of-the-week-under-5"),
    "thornebros": ("www.thornebros.com", "end-of-line-deals"),
    "mossycreek": ("mossycreekflyfishing.com", "sale"),
    "paddleva": ("paddleva.com", "clearance"),
}


@pytest.mark.parametrize("slug", STORES)
def test_config_fallback_and_migration_agree(slug):
    host, _ = STORES[slug]
    config = yaml.safe_load((ROOT / "config" / "retailers.yaml").read_text(encoding="utf-8"))
    entry = next(r for r in config["retailers"] if r["slug"] == slug)
    adapter = get_adapter(slug)

    assert entry["enabled"] is (slug not in PAUSED_STORES) and entry["stealth_approved"] is False
    assert entry["allowed_hosts"] == [host]
    assert FALLBACK_ALLOWED_HOSTS[slug] == {host}
    assert entry["base_url"] == adapter.base_url == f"https://{host}"
    seed = (ROOT / "db" / "migrations" / "023_seed_clearance_shopify_stores.up.sql").read_text(
        encoding="utf-8")
    assert f"'{adapter.discovery_url()}', 'other'" in seed


@pytest.mark.parametrize("slug", STORES)
def test_collection_parses_to_listings_with_claimed_was_price(slug):
    host, handle = STORES[slug]
    adapter = get_adapter(slug)
    assert adapter.discovery_url() == f"https://{host}/collections/{handle}/products.json"

    task = SimpleNamespace(id=1, url=adapter.discovery_url(),
                           page_type=PageType.CLEARANCE_LISTING, params={})
    request = adapter.build_request(task)
    result = adapter.parse(FetchResponse(
        request=request, status=200, final_url=request.url, headers={},
        body=(ROOT / "tests" / "fixtures" / slug / "collection.json").read_bytes(),
        elapsed_ms=1, fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT",
        snapshot_ref="fixture"))

    assert result.outcome == ResponseOutcome.OK
    assert len(result.listings) == len(result.discovered) == 3
    assert all(l.url.startswith(f"https://{host}/products/") for l in result.listings)
    offers = [l.offers[0] for l in result.listings]
    assert all(o.seller_key == slug and o.price_cents > 0 for o in offers)
    assert [o.claimed_reference_cents is not None for o in offers] == [True, True, False]
