"""One store page costs a fixed number of database statements, and the
page-wide deal book answers like the one-offer book it replaces."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from fpt.store.batch_deal_book import BatchDealBook
from fpt.store.deal_book import SqlDealBook

from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._shopify import product, rows, run_shopify, variant

_PAGE_CEILING = 50  # statements for a whole one-page tick


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture()
def statements(monkeypatch):
    """Every statement any cursor sends, one round trip each."""
    sent: list[str] = []
    for name in ("execute", "executemany"):
        original = getattr(psycopg.Cursor, name)

        def counted(self, query, *args, _original=original, **kwargs):
            sent.append(str(query))
            return _original(self, query, *args, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, name, counted)
    return sent


def _page(products: int, variants: int, price: str):
    return [
        product(p, [variant(p * 100 + v, price if v else "10.00") for v in range(variants)])
        for p in range(1, products + 1)
    ]


@pytest.mark.parametrize("products, variants", [(2, 2), (40, 10)])
def test_statements_do_not_grow_with_the_page(fresh_db, monkeypatch, statements, products, variants):
    """First sight, then a run that refreshes some deals and expires others."""
    counts = []
    for hours, price in ((24, "40.00"), (12, "40.00"), (0, "90.00")):
        statements.clear()
        run_shopify(monkeypatch, _page(products, variants, price), _now() - timedelta(hours=hours))
        counts.append(len(statements))

    assert rows(fresh_db, "SELECT count(*) FROM listings") == [(products * variants,)]
    assert rows(fresh_db, "SELECT count(*) FROM deals WHERE status = 'EXPIRED'")[0][0] > 0
    assert max(counts) <= _PAGE_CEILING, counts


def test_a_row_the_bulk_enroll_cannot_store_does_not_lose_the_page(fresh_db, monkeypatch):
    bad = product(2, [variant(21, "40.00")])
    bad["title"] = "x"
    bad["variants"][0]["price"] = "99999999999.00"  # overflows the column
    bad["variants"][0]["available"] = False  # enrolled as a grid row, never stored as a listing
    good = product(1, [variant(11, "40.00")])

    summary = run_shopify(monkeypatch, [good, bad], _now())

    page = summary["retailers"][0]["pages"][0]
    assert page["enrolled"]["items_skipped"] == 1 and page["enrolled"]["hits"] == 1
    assert rows(fresh_db, "SELECT count(*) FROM deals WHERE status = 'ACTIVE'") == [(1,)]


def test_the_page_book_finds_the_same_verified_references(fresh_db, monkeypatch):
    """Own 90-day history for one offer, another store's price for a second."""
    items = [product(1, [variant(11, "40.00", title="6 Pack")]),
             product(2, [variant(21, "40.00", title="6 Pack")])]
    run_shopify(monkeypatch, items, _now())
    history, shared = [r[0] for r in rows(
        fresh_db, "SELECT o.id FROM offers o JOIN listings l ON l.id = o.listing_id "
                  "ORDER BY l.retailer_sku")]
    for day in range(1, 41):
        fresh_db.execute(
            "INSERT INTO price_observations (offer_id, crawl_task_id, task_kind, observed_at, "
            "observed_date_et, price_cents, on_clearance, availability, quality, adapter_version, "
            "snapshot_ref) SELECT offer_id, crawl_task_id, task_kind, now() - %(age)s, "
            "CURRENT_DATE - %(day)s, 8000 + %(day)s, false, 'IN_STOCK', 'OK', adapter_version, "
            "'history' FROM price_observations WHERE offer_id = %(offer)s "
            "ORDER BY observed_at DESC LIMIT 1",
            {"age": timedelta(days=day), "day": day, "offer": history},
        )
    # The same variant, listed by another store.
    fresh_db.execute(
        "INSERT INTO sellers (retailer_id, seller_key, seller_type) "
        "SELECT id, 'other', 'FIRST_PARTY' FROM retailers WHERE slug = 'fishingonline'")
    fresh_db.execute(
        "INSERT INTO listings (retailer_id, retailer_sku, url, title_raw, variant_label_raw, "
        "attributes_raw, attributes_norm, variant_key_observed, unit_count, variant_id, match_status) "
        "SELECT r.id, 'elsewhere', 'https://www.fishingonline.com/p', title_raw, variant_label_raw, "
        "'{}', '{}', variant_key_observed, unit_count, variant_id, 'manual' FROM listings l, retailers r "
        "WHERE r.slug = 'fishingonline' AND l.retailer_sku = 'SKU21'")
    fresh_db.execute(
        "UPDATE listings SET match_status = 'manual' WHERE retailer_sku = 'SKU21'")
    fresh_db.execute(
        "INSERT INTO offers (listing_id, seller_id, offer_key, condition, condition_group) "
        "SELECT l.id, s.id, 'other|NEW', 'NEW', 'NEW' FROM listings l, sellers s "
        "WHERE l.retailer_sku = 'elsewhere' AND s.seller_key = 'other'")
    fresh_db.execute(
        "INSERT INTO price_observations (offer_id, crawl_task_id, task_kind, observed_at, "
        "observed_date_et, price_cents, on_clearance, availability, quality, adapter_version, "
        "snapshot_ref) SELECT o.id, crawl_task_id, task_kind, now(), CURRENT_DATE, 7500, false, "
        "'IN_STOCK', 'OK', adapter_version, 'elsewhere' FROM offers o, price_observations po "
        "WHERE o.offer_key = 'other|NEW' AND po.offer_id = %s LIMIT 1", (shared,))

    cur = fresh_db.cursor()
    batch = BatchDealBook(cur)
    batch.load([history, shared], {})
    one = SqlDealBook(cur)

    for offer_id in (history, shared):
        assert batch.offer_context(offer_id) == one.offer_context(offer_id)
        assert batch.verified_reference(offer_id) == one.verified_reference(offer_id)
    assert batch.verified_reference(history).kind == "OWN_HISTORY_MEDIAN_90D"
    assert batch.verified_reference(shared).kind == "CROSS_RETAILER_NEW"


def test_the_longest_waiting_store_is_read_first(fresh_db, monkeypatch):
    import fpt.cli as cli_module

    configured = [{"slug": s} for s in ("fishingonline", "discounttackle", "rodlocker")]
    fresh_db.execute(
        "UPDATE discovery_pages p SET last_swept_at = now() - CASE r.slug "
        "WHEN 'fishingonline' THEN interval '1 hour' ELSE interval '2 days' END "
        "FROM retailers r WHERE r.id = p.retailer_id AND r.slug IN ('fishingonline', 'discounttackle')")

    ordered = cli_module._least_recently_swept_first(fresh_db, configured)

    assert [r["slug"] for r in ordered] == ["rodlocker", "discounttackle", "fishingonline"]
