"""One listing per variant: identity with rows from earlier runs, and partial
sweeps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import fpt.cli as cli_module
from fpt.core.models import FetchResponse

from tests.integration._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import SavedPages, export_deals, export_second_tier_deals, store_config
from tests.integration._shopify import KEY, listing_body, product, rows, run_shopify, variant


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _listings(conn):
    return rows(conn, "SELECT retailer_sku, variant_label_raw FROM listings ORDER BY retailer_sku")


def test_each_variant_is_its_own_listing_with_its_own_facts(fresh_db, monkeypatch):
    items = [product(1, [variant(11, "40.00", title="Red"),
                         variant(12, "90.00", title="Blue"),           # 10% off: no deal
                         variant(13, "20.00", was=None, title="Green")])]
    run_shopify(monkeypatch, items, _now())

    assert _listings(fresh_db) == [("SKU11", "Red"), ("SKU12", "Blue"), ("SKU13", "Green")]
    deals = export_deals(fresh_db)
    assert [(d["price_cents"], d["variant_label"], d["product_name"], d["brand"]) for d in deals] == [
        (4000, "Red", "Item 1", "Acme")]
    raw, norm = rows(fresh_db, "SELECT attributes_raw, attributes_norm FROM listings "
                               "WHERE retailer_sku = 'SKU11'")[0]
    assert raw["_shopify_product_type"] == "Lures"
    assert raw["_shopify_image_url"] == "https://cdn.shopify.com/1.jpg"
    assert norm == {"color": "Red"}


def test_blank_and_reused_skus_stay_separate(fresh_db, monkeypatch):
    items = [product(1, [variant(11, "40.00", sku=""), variant(12, "40.00", sku="")]),
             product(2, [variant(21, "40.00", sku="SHARED")]),
             product(3, [variant(31, "40.00", sku="SHARED")])]
    run_shopify(monkeypatch, items, _now() - timedelta(hours=12))
    run_shopify(monkeypatch, items, _now())

    assert [sku for sku, _ in _listings(fresh_db)] == ["11", "12", "31", "SHARED"]
    assert len(export_deals(fresh_db)) == 4


def _old_grid_row(conn, monkeypatch, product_id: int, price: str, at: datetime):
    """A row as the previous grid path stored it: keyed by product id."""
    run_shopify(monkeypatch, [product(product_id, [variant(product_id * 10, price)])], at)
    conn.execute("UPDATE listings SET retailer_sku = %s, attributes_raw = '{}'", (str(product_id),))
    conn.execute("UPDATE offers SET offer_key = %s", (f"{product_id}|grid",))


def test_a_single_variant_takes_over_its_old_grid_row_and_deal(fresh_db, monkeypatch):
    _old_grid_row(fresh_db, monkeypatch, 1, "40.00", _now() - timedelta(hours=12))
    before = rows(fresh_db, "SELECT id, offer_id FROM deals")

    run_shopify(monkeypatch, [product(1, [variant(10, "40.00")])], _now())

    assert rows(fresh_db, "SELECT id, offer_id FROM deals") == before
    assert _listings(fresh_db) == [("1", "")]
    assert rows(fresh_db, "SELECT count(*), min(offer_key) FROM offers") == [(1, "1|grid")]


def test_an_old_grid_deal_for_a_multi_variant_product_is_closed(fresh_db, monkeypatch):
    _old_grid_row(fresh_db, monkeypatch, 1, "40.00", _now() - timedelta(hours=12))

    run_shopify(monkeypatch, [product(1, [variant(11, "40.00"), variant(12, "45.00")])], _now())

    assert sorted(d["price_cents"] for d in export_deals(fresh_db)) == [4000, 4500]
    assert rows(fresh_db, "SELECT status, expire_reason FROM deals ORDER BY id LIMIT 1") == [
        ("EXPIRED", "superseded_by_variant")]
    assert rows(fresh_db, "SELECT is_active FROM offers WHERE offer_key = '1|grid'") == [(False,)]


def test_a_row_stored_from_the_product_page_is_reused_by_sku(fresh_db, monkeypatch):
    items = [product(1, [variant(11, "40.00"), variant(12, "45.00")])]
    run_shopify(monkeypatch, items, _now() - timedelta(hours=12))
    fresh_db.execute("UPDATE listings SET attributes_raw = attributes_raw - '_shopify_variant_id'")

    run_shopify(monkeypatch, items, _now())

    assert rows(fresh_db, "SELECT count(*) FROM listings") == [(2,)]
    assert rows(fresh_db, "SELECT count(*) FROM deals") == [(2,)]


class _Refusing(SavedPages):
    """Answers 429 to any listing page after the first."""

    def fetch(self, request, egress, user_agent, timeout_s):
        if "page=" in request.url:
            self.requested.append(request.url)
            return FetchResponse(
                request=request, status=429, final_url=request.url, headers={}, body=b"slow down",
                elapsed_ms=1, fetched_at=self.at, egress_mode="DIRECT", snapshot_ref="429")
        return super().fetch(request, egress, user_agent, timeout_s)


def test_a_429_stops_the_store_and_marks_the_sweep_partial(fresh_db, monkeypatch):
    first = [product(n, [variant(n * 10, "40.00")]) for n in range(1, 251)]
    missed = [product(999, [variant(9990, "40.00")])]
    now = _now()
    run_shopify(monkeypatch, missed, now - timedelta(hours=12))
    monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [store_config("discounttackle")])
    fetcher = _Refusing({KEY: listing_body(first)}, now)

    summary = cli_module.run_tick(fetcher=fetcher, now=now, resolver=RESOLVER, sleep_fn=lambda s: None)

    store = summary["retailers"][0]
    assert store["pages"][0]["sweep"] == "partial"
    assert "queue" not in store
    assert len(fetcher.requested) == 2
    assert rows(fresh_db, "SELECT status FROM deals d JOIN offers o ON o.id = d.offer_id "
                          "JOIN listings l ON l.id = o.listing_id WHERE l.retailer_sku = 'SKU9990'") == [("ACTIVE",)]


def test_a_full_sweep_is_marked_complete(fresh_db, monkeypatch):
    summary = run_shopify(monkeypatch, [product(1, [variant(11, "60.00")])], _now())
    assert summary["retailers"][0]["pages"][0]["sweep"] == "complete"
    assert "limit=250" in summary["requested"][0]
    assert export_second_tier_deals(fresh_db)


def test_running_out_of_time_inside_a_page_keeps_what_was_stored(fresh_db, monkeypatch):
    items = [product(n, [variant(n * 10, "40.00")]) for n in range(1, 6)]
    monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [store_config("discounttackle")])
    ticks = iter(range(1000))  # one "second" per time check

    summary = cli_module.run_tick(
        fetcher=SavedPages({KEY: listing_body(items)}, _now()), resolver=RESOLVER,
        sleep_fn=lambda s: None, deadline_seconds=5, wall_clock=lambda: next(ticks),
    )

    assert summary["retailers"][0]["pages"][0]["sweep"] == "partial"
    assert 0 < rows(fresh_db, "SELECT count(*) FROM listings")[0][0] < 5
