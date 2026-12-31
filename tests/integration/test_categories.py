"""Categories, hidden clothing, per-category minimum saving, product photos and
the duplicate guard (clearance fix plan step 2c)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fpt.export import queries
from fpt.store.backfill_categories import backfill
from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import export_deals
from tests.integration._shopify import product, rows, run_shopify, variant


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _item(product_id, title, product_type, price="10.00", was="30.00"):
    item = product(product_id, [variant(product_id * 10, price, was)], title=title)
    item["product_type"] = product_type
    return item


def _published(conn) -> dict[str, dict]:
    return {d["product_name"]: d for d in export_deals(conn)}


def test_clothing_is_hidden_from_the_feed_and_the_gate_count(fresh_db, monkeypatch):  # noqa: F811
    run_shopify(monkeypatch, [
        _item(1, "Performance Hoodie", "Shirts & Tops"),
        _item(2, "Chest Wader", "Chest Waders", "50.00", "150.00"),
    ], _now())

    assert set(_published(fresh_db)) == {"Chest Wader"}
    assert rows(fresh_db, "SELECT name, category, is_hidden FROM products ORDER BY name") == [
        ("Chest Wader", "waders", False), ("Performance Hoodie", "apparel", True)]
    assert rows(fresh_db, "SELECT count(*) FROM deals WHERE status = 'ACTIVE'") == [(2,)]
    assert queries.fetch_fresh_active_deal_count(fresh_db) == 1


def test_minimum_saving_follows_the_category(fresh_db, monkeypatch):  # noqa: F811
    run_shopify(monkeypatch, [
        _item(1, "Angler Kayak Short", "Kayaks", "49.00", "98.99"),       # saves $49.99
        _item(2, "Angler Kayak Long", "Kayaks", "900.00", "1800.00"),
        _item(3, "Squarebill Crankbait", "Hard Baits", "2.00", "4.00"),   # saves $2 at 50%
        _item(4, "Fish Finder 7", "Electronics", "49.99", "99.00"),       # saves $49.01
    ], _now())

    published = _published(fresh_db)
    assert set(published) == {"Angler Kayak Long", "Squarebill Crankbait"}
    assert published["Angler Kayak Long"]["category"] == "kayak"
    assert published["Squarebill Crankbait"]["category"] == "hard_bait"


def test_photo_reaches_the_feed_and_a_badge_is_passed_over(fresh_db, monkeypatch):  # noqa: F811
    item = _item(1, "Trick Worm", "Soft Baits")
    item["images"] = [{"src": "//cdn.shopify.com/files/sale_badge.png"},
                      {"src": "https://cdn.shopify.com/files/worm.jpg"}]
    run_shopify(monkeypatch, [item], _now())
    assert _published(fresh_db)["Trick Worm"]["image_url"] == "https://cdn.shopify.com/files/worm.jpg"

    item["images"] = []  # a later page with no photo keeps the stored one
    run_shopify(monkeypatch, [item], _now())
    assert rows(fresh_db, "SELECT image_url FROM listings") == [
        ("https://cdn.shopify.com/files/worm.jpg",)]


def _as_before_classification(conn):
    conn.execute("UPDATE products SET category = 'other', is_hidden = false, original_category = NULL")


def test_a_reclassified_product_is_not_stored_twice(fresh_db, monkeypatch):  # noqa: F811
    item = _item(1, "Trick Worm", "Soft Baits")
    run_shopify(monkeypatch, [item], _now() - timedelta(hours=12))
    _as_before_classification(fresh_db)

    item["variants"].append(variant(11, "10.00", "30.00", title="Red"))  # a new colour too
    run_shopify(monkeypatch, [item], _now())

    assert rows(fresh_db, "SELECT category, original_category FROM products") == [
        ("soft_bait", "other")]
    assert rows(fresh_db, "SELECT count(*), count(DISTINCT variant_id) FROM listings") == [(2, 2)]
    assert rows(fresh_db, "SELECT count(*) FROM product_variants") == [(2,)]


def test_reclassifying_into_a_taken_key_does_not_fail_the_page(fresh_db, monkeypatch):  # noqa: F811
    item = _item(1, "Trick Worm", "Soft Baits")
    run_shopify(monkeypatch, [item], _now() - timedelta(hours=12))
    # The listing's product is still 'other' while another row holds the target key.
    _as_before_classification(fresh_db)
    fresh_db.execute("""
        INSERT INTO products (slug, brand_id, name, model_key, category, origin)
        SELECT slug || '-twin', brand_id, name, model_key, 'soft_bait', 'auto_created' FROM products
    """)

    run_shopify(monkeypatch, [item], _now())

    assert rows(fresh_db, "SELECT category FROM products ORDER BY id") == [("soft_bait",)] * 2
    assert rows(fresh_db, "SELECT count(DISTINCT model_key) FROM products") == [(2,)]


def test_backfill_keeps_originals_and_a_second_run_changes_nothing(fresh_db, monkeypatch):  # noqa: F811
    run_shopify(monkeypatch, [
        _item(1, "Performance Hoodie", "Shirts & Tops"),
        _item(2, "Trick Worm", "Soft Baits"),
    ], _now() - timedelta(hours=12))
    _as_before_classification(fresh_db)
    fresh_db.execute("UPDATE products SET name = 'Green Pumpkin'")
    fresh_db.execute("UPDATE listings SET image_url = NULL")

    first = backfill(fresh_db)
    second = backfill(fresh_db)

    assert (first.recategorised, first.renamed, first.hidden_changed, first.images) == (2, 2, 1, 2)
    assert (second.recategorised, second.renamed, second.hidden_changed, second.images) == (0, 0, 0, 0)
    assert rows(fresh_db, """
        SELECT name, category, is_hidden, original_name, original_category
        FROM products ORDER BY name""") == [
        ("Performance Hoodie", "apparel", True, "Green Pumpkin", "other"),
        ("Trick Worm", "soft_bait", False, "Green Pumpkin", "other"),
    ]

    run_shopify(monkeypatch, [_item(2, "Trick Worm", "Soft Baits")], _now())
    assert rows(fresh_db, "SELECT count(*) FROM products") == [(2,)]
