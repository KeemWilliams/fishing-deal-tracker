"""The publish rule through real ticks: first sight up to 85% off, a later run
above that, two tiers, and rows left over from the old two-fetch rule."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import export_deals, export_second_tier_deals
from tests.integration._shopify import product, run_shopify, rows, variant


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _at(hours_ago: float) -> datetime:
    return _now() - timedelta(hours=hours_ago)


def _one(price: str, was: str = "100.00", **kw):
    return [product(1, [variant(11, price, was, **kw)])]


def _statuses(conn):
    return rows(conn, "SELECT status, reject_reason FROM deals ORDER BY id")


def test_a_deal_publishes_in_run_1_and_is_still_live_after_run_2(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("40.00"), _at(12))
    first = export_deals(fresh_db)
    run_shopify(monkeypatch, _one("40.00"), _now())

    assert [d["price_cents"] for d in first] == [4000]
    assert [d["deal_id"] for d in export_deals(fresh_db)] == [first[0]["deal_id"]]
    assert _statuses(fresh_db) == [("ACTIVE", None)]
    stored = rows(fresh_db, "SELECT confirming_observation_id = detected_observation_id FROM deals")
    assert stored == [(True,)]
    assert rows(fresh_db, "SELECT count(*) FROM crawl_tasks WHERE kind = 'CONFIRM'") == [(0,)]


@pytest.mark.parametrize("price, published", [("15.00", True), ("14.99", False), ("5.00", False)])
def test_first_sight_limit_is_85_percent(fresh_db, monkeypatch, price, published):
    run_shopify(monkeypatch, _one(price), _now())
    assert bool(export_deals(fresh_db)) is published


def test_a_deep_discount_waits_for_a_later_run(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("10.00"), _at(12))
    run_shopify(monkeypatch, _one("10.00"), _at(11.9))  # the same run again does not count
    assert export_deals(fresh_db) == []
    assert _statuses(fresh_db) == [("CONFIRMING", None)]

    run_shopify(monkeypatch, _one("10.00"), _now())

    assert [d["discount_pct"] for d in export_deals(fresh_db)] == [90.0]


def test_a_deep_discount_survives_one_missed_run(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("10.00"), _at(24))
    run_shopify(monkeypatch, _one("10.00"), _now())
    assert [d["price_cents"] for d in export_deals(fresh_db)] == [1000]


def test_a_second_sighting_after_48_hours_starts_over(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("10.00"), _at(60))
    run_shopify(monkeypatch, _one("10.00"), _now())
    assert export_deals(fresh_db) == []
    assert _statuses(fresh_db) == [("REJECTED", "confirm_stale"), ("CONFIRMING", None)]


def test_over_95_percent_is_rejected_every_time(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("4.00"), _at(12))
    run_shopify(monkeypatch, _one("4.00"), _now())
    assert export_deals(fresh_db) == []
    assert set(_statuses(fresh_db)) == {("REJECTED", "implausible_discount")}


@pytest.mark.parametrize("price, was, tier", [
    ("60.00", "119.99", "main"),    # 49.9958 rounds to 50.00
    ("120.84", "241.67", "main"),
    ("50.01", "100.00", "second"),  # 49.99
    ("70.00", "100.00", "second"),
    ("70.01", "100.00", None),      # 29.99
])
def test_tier_boundaries(fresh_db, monkeypatch, price, was, tier):
    run_shopify(monkeypatch, _one(price, was), _now())
    assert bool(export_deals(fresh_db)) is (tier == "main")
    assert bool(export_second_tier_deals(fresh_db)) is (tier == "second")


def test_a_deal_moves_between_tiers(fresh_db, monkeypatch):
    def tiers():
        return ([d["price_cents"] for d in export_deals(fresh_db)],
                [d["price_cents"] for d in export_second_tier_deals(fresh_db)])

    run_shopify(monkeypatch, _one("60.00"), _at(30))  # inside the 36 hour limit
    assert tiers() == ([], [6000])
    run_shopify(monkeypatch, _one("40.00"), _at(20))  # price drops into the main tier
    assert tiers() == ([4000], [])
    run_shopify(monkeypatch, _one("60.00"), _at(10))  # and rises back
    assert tiers() == ([], [6000])
    run_shopify(monkeypatch, _one("80.00"), _now())   # 20% is no deal at all
    assert tiers() == ([], [])


def test_a_published_deal_that_drops_past_85_percent_needs_a_second_sighting(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("25.00"), _at(24))
    run_shopify(monkeypatch, _one("10.00"), _at(12))
    assert export_deals(fresh_db) == []
    run_shopify(monkeypatch, _one("10.00"), _now())
    assert [d["price_cents"] for d in export_deals(fresh_db)] == [1000]


def test_uncategorised_items_still_need_a_10_dollar_saving(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("0.97", "2.97"), _now())
    assert export_deals(fresh_db) == []


@pytest.mark.parametrize("category, price, was, published", [
    ("hard_bait", "0.97", "2.97", True),   # saves exactly $2
    ("hard_bait", "0.98", "2.97", False),
    ("rod", "20.00", "29.99", False),      # saves $9.99
    ("rod", "20.00", "40.00", True),
])
def test_minimum_saving_follows_the_category(fresh_db, monkeypatch, category, price, was, published):
    fresh_db.execute("UPDATE discovery_pages SET category_hint = %s", (category,))
    run_shopify(monkeypatch, _one(price, was), _now())
    assert bool(export_deals(fresh_db)) is published


@pytest.mark.parametrize("available", [False, None, "false", "true"])
def test_a_variant_not_known_to_be_in_stock_is_never_published(fresh_db, monkeypatch, available):
    run_shopify(monkeypatch, _one("40.00", available=available), _now())
    assert export_deals(fresh_db) == []
    assert rows(fresh_db, "SELECT count(*) FROM price_observations WHERE availability = 'IN_STOCK'") == [(0,)]


def test_selling_out_closes_a_published_and_a_waiting_deal(fresh_db, monkeypatch):
    def page(available):
        return [product(1, [variant(11, "40.00", available=available)]),
                product(2, [variant(21, "10.00", available=available)])]

    run_shopify(monkeypatch, page(True), _at(12))
    run_shopify(monkeypatch, page(False), _now())

    assert export_deals(fresh_db) == []
    assert rows(fresh_db, "SELECT status, coalesce(expire_reason, reject_reason) FROM deals ORDER BY status") == [
        ("EXPIRED", "sold_out"), ("REJECTED", "sold_out")]


# --- rows left by the old rule ------------------------------------------------

def _make_legacy(conn, status: str, hours_ago: float):
    """Turns the one deal into what the two-fetch rule left behind."""
    held = status == "HELD_REVIEW"
    deal_id, offer_id = rows(conn, "SELECT id, offer_id FROM deals")[0]
    conn.execute(
        "UPDATE deals SET status = %s, confirmed_at = NULL, "
        "confirming_observation_id = CASE WHEN %s THEN detected_observation_id END, "
        "detected_at = %s WHERE id = %s",
        (status, held, _at(hours_ago), deal_id),
    )
    conn.execute(
        "INSERT INTO crawl_tasks (retailer_id, kind, priority, page_type, url, deal_id, dedupe_key, "
        "not_before, deadline, status) SELECT l.retailer_id, 'CONFIRM', 10, 'PRODUCT', l.url, %s, %s, %s, %s, 'QUEUED' "
        "FROM offers o JOIN listings l ON l.id = o.listing_id WHERE o.id = %s",
        (deal_id, f"CONFIRM:{deal_id}", _at(hours_ago - 0.2), _at(hours_ago - 3), offer_id),
    )


@pytest.mark.parametrize("status", ["CONFIRMING", "HELD_REVIEW"])
@pytest.mark.parametrize("price", ["40.00", "10.00"])
def test_a_legacy_row_follows_the_new_rule_on_its_next_sighting(fresh_db, monkeypatch, status, price):
    run_shopify(monkeypatch, _one(price), _at(12))
    _make_legacy(fresh_db, status, 12)

    run_shopify(monkeypatch, _one(price), _now())

    assert [d["price_cents"] for d in export_deals(fresh_db)] == [int(float(price) * 100)]
    assert rows(fresh_db, "SELECT status FROM deals") == [("ACTIVE",)]
    assert rows(fresh_db, "SELECT status FROM crawl_tasks WHERE kind = 'CONFIRM'") == [("EXPIRED",)]


def test_an_old_3_hour_deadline_no_longer_rejects_an_unseen_deal(fresh_db, monkeypatch):
    run_shopify(monkeypatch, _one("10.00"), _at(12))
    _make_legacy(fresh_db, "CONFIRMING", 12)

    run_shopify(monkeypatch, [], _now())  # the listing no longer carries it

    assert rows(fresh_db, "SELECT status, reject_reason FROM deals") != [("REJECTED", "confirm_deadline_missed")]


def test_a_deep_product_page_deal_is_confirmed_by_the_next_run(fresh_db, monkeypatch):
    item = product(1, [variant(11, "10.00")])

    def product_page_run(at):
        hidden = {**item, "variants": [{k: v for k, v in item["variants"][0].items() if k != "id"}]}
        page = {**item, "options": ["Color"], "images": [], "variants": [
            {**item["variants"][0], "price": 1000, "compare_at_price": 10000}]}
        run_shopify(monkeypatch, [hidden], at,
                    bodies={"discounttackle.com/products/item-1.js": json.dumps(page).encode()})

    product_page_run(_at(12))
    assert export_deals(fresh_db) == []
    assert rows(fresh_db, "SELECT status FROM crawl_tasks WHERE kind = 'CONFIRM'") == [("QUEUED",)]

    product_page_run(_now())

    assert [d["price_cents"] for d in export_deals(fresh_db)] == [1000]
    assert rows(fresh_db, "SELECT status FROM crawl_tasks WHERE kind = 'CONFIRM'") == [("DONE",)]


def test_export_writes_the_second_tier_to_its_own_file(fresh_db, monkeypatch, tmp_path):
    from fpt.export import runner
    from fpt.export.storage import LocalStorage

    run_shopify(monkeypatch, [product(1, [variant(11, "40.00")]), product(2, [variant(21, "60.00")])], _now())
    outcome = runner.run_export(fresh_db, LocalStorage(base_dir=str(tmp_path)))

    assert outcome.promoted, outcome.gate_failures
    main = json.loads((tmp_path / "latest" / "deals.json").read_text(encoding="utf-8"))["deals"]
    second = json.loads((tmp_path / "latest" / "deals-30-49.json").read_text(encoding="utf-8"))["deals"]
    assert [d["discount_pct"] for d in main] == [60.0]
    assert [d["discount_pct"] for d in second] == [40.0]
    assert outcome.counts["claimed_deals"] == 1
