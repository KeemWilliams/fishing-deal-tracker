"""Variant parsing and paging for Shopify collection pages, against saved pages.
No database, no network."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fpt.adapters.registry import get_adapter
from fpt.core.models import Availability, FetchResponse, PageType
from fpt.export import build

REAL = Path(__file__).parent / "fixtures" / "real_pages"
BASE = "https://discounttackle.com/collections/clearance/products.json"


class _Task:
    def __init__(self, url):
        self.id, self.url, self.page_type, self.params = 1, url, PageType.CLEARANCE_LISTING, {}


def _parse(body: bytes, url: str = BASE):
    adapter = get_adapter("discounttackle")
    request = adapter.build_request(_Task(url))
    return request, adapter.parse(FetchResponse(
        request=request, status=200, final_url=request.url, headers={}, body=body, elapsed_ms=1,
        fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="saved"))


@pytest.mark.real_pages
def test_every_variant_of_a_saved_page_is_read_with_its_own_values():
    body = (REAL / "shopify_tackleshack_sale.json").read_bytes()
    source = {str(v["id"]): v for p in json.loads(body)["products"] for v in p["variants"]}

    _, result = _parse(body)

    assert len(result.listings) == len(source)
    for listing in result.listings:
        variant = source[listing.meta_raw["_shopify_variant_id"]]
        offer = listing.offers[0]
        assert offer.price_cents == round(float(variant["price"]) * 100)
        assert offer.availability == (
            Availability.IN_STOCK if variant["available"] else Availability.OUT_OF_STOCK)


@pytest.mark.real_pages
def test_first_request_asks_for_250_and_a_full_page_points_to_the_next():
    full = (REAL / "shopify_tackleaddict_250.json").read_bytes()

    request, result = _parse(full)

    assert request.url == f"{BASE}?limit=250"
    assert result.next_page_url == f"{BASE}?limit=250&page=2"
    _, second = _parse(full, result.next_page_url)
    assert second.next_page_url == f"{BASE}?limit=250&page=3"


@pytest.mark.real_pages
def test_a_short_page_ends_the_sweep():
    _, result = _parse((REAL / "shopify_tackleshack_sale.json").read_bytes())
    assert result.next_page_url is None


def test_a_store_that_never_succeeded_has_no_last_success():
    row = {"slug": "x", "name": "X", "last_successful_fetch_at": None,
           "last_discovery_sweep_at": None, "breaker_open_until": None}
    meta = build.build_retailer_meta(row, now=datetime.now(timezone.utc))
    assert meta["last_successful_fetch_at"] is None
    assert meta["stale"] is True


def test_a_store_is_stale_after_36_hours():
    assert build.STALE_AFTER_HOURS == 36


def test_products_with_the_biggest_discounts_are_stored_first():
    """A run can end in the middle of a page, and the next one starts over, so
    anything left for last could go unread every time."""
    from fpt.scheduler.variant_ingest import products_by_discount

    def item(product_id, price, was):
        return {"id": product_id, "handle": f"p{product_id}", "title": "T", "vendor": "V", "options": [],
                "variants": [{"id": product_id * 10, "price": price, "compare_at_price": was,
                              "available": True, "title": "Default Title"}]}

    body = json.dumps({"products": [
        item(1, "10.00", None), item(2, "60.00", "100.00"), item(3, "20.00", "100.00")]}).encode()
    _, result = _parse(body)

    order = [group[0].url.rsplit("/", 1)[1] for group in products_by_discount(result.listings)]

    assert order == ["p3", "p2", "p1"]
