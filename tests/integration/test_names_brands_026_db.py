"""Migration 026 (names, labels, brands and categories stored wrong) and the
brand a later sighting gives a product stored as 'Unknown'."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._shopify import product, rows, run_shopify, variant

_MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"


def _run(conn, direction: str) -> None:
    sql = (_MIGRATIONS / f"026_fix_names_brands_categories.{direction}.sql").read_text("utf-8")
    with conn.transaction():
        conn.execute(sql)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _store(conn, monkeypatch, items, slugs):
    """Stores `items` with today's code; `slugs` renames by store title."""
    run_shopify(monkeypatch, items, _now() - timedelta(hours=7))
    for title, slug in slugs.items():
        conn.execute("UPDATE products SET slug = %s WHERE name = %s", (slug, title))


def _snapshot(conn):
    return (
        rows(conn, "SELECT slug, name, category, brand_id, model_key, original_name, "
                   "original_category FROM products ORDER BY id"),
        rows(conn, "SELECT label, variant_key FROM product_variants ORDER BY id"),
        rows(conn, "SELECT count(*) FROM price_observations"),
    )


def _bad_rows(conn, monkeypatch):
    items = [
        product(1, [variant(10, "10.00", title="Left"), variant(11, "11.00", title="Right")],
                title="Max Toro Reel"),
        product(2, [variant(20, "10.00")], title="Winch Rod"),
        product(3, [variant(30, "10.00", title="Accessory Pocket")], title="PFD Pockets"),
        product(4, [variant(40, "10.00")], title="Trojan Motive SCS225 Battery"),
    ]
    _store(conn, monkeypatch, items,
           {"Trojan Motive SCS225 Battery": "trojan-motive-scs225-battery-trojan-motive-scs225-battery"})
    # What the old code stored: the first variant's value as the product's name.
    conn.execute("UPDATE products SET name = 'Left' WHERE name = 'Max Toro Reel'")
    conn.execute("UPDATE products SET name = 'Default Title' WHERE name = 'Winch Rod'")
    conn.execute("UPDATE product_variants pv SET label = 'Default Title' FROM products p "
                 "WHERE p.id = pv.product_id AND p.name = 'Default Title'")
    conn.execute("UPDATE products SET category = 'other' WHERE name LIKE 'Trojan%%'")
    conn.execute("INSERT INTO brands (name, name_key) VALUES ('Unknown', 'unknown') "
                 "ON CONFLICT (name_key) DO NOTHING")
    conn.execute("UPDATE products SET brand_id = (SELECT id FROM brands WHERE name_key = 'unknown') "
                 "WHERE name = 'PFD Pockets'")


def _by_title(conn):
    return {r[0]: r[1:] for r in rows(
        conn, "SELECT l.title_raw, p.name, p.slug, p.category, b.name, pv.label "
              "FROM listings l JOIN product_variants pv ON pv.id = l.variant_id "
              "JOIN products p ON p.id = pv.product_id JOIN brands b ON b.id = p.brand_id "
              "ORDER BY l.id DESC")}


def test_026_fixes_stored_rows_and_keeps_slugs_and_prices(fresh_db, monkeypatch):  # noqa: F811
    _bad_rows(fresh_db, monkeypatch)
    slugs = rows(fresh_db, "SELECT slug FROM products ORDER BY id")
    observations = rows(fresh_db, "SELECT count(*) FROM price_observations")

    _run(fresh_db, "up")

    fixed = _by_title(fresh_db)
    assert fixed["Max Toro Reel"][0] == "Max Toro Reel"
    assert fixed["Max Toro Reel"][4] == "Left"
    assert (fixed["Winch Rod"][0], fixed["Winch Rod"][4]) == ("Winch Rod", "Winch Rod")
    assert fixed["PFD Pockets"][3] == "Acme"
    assert fixed["PFD Pockets"][4] == "Accessory Pocket"
    assert fixed["Trojan Motive SCS225 Battery"][2] == "electronics"
    assert rows(fresh_db, "SELECT slug FROM products ORDER BY id") == slugs
    assert rows(fresh_db, "SELECT count(*) FROM price_observations") == observations


def test_026_runs_twice_and_goes_down_and_up(fresh_db, monkeypatch):  # noqa: F811
    _bad_rows(fresh_db, monkeypatch)
    before = _snapshot(fresh_db)

    _run(fresh_db, "up")
    after = _snapshot(fresh_db)
    _run(fresh_db, "up")
    assert _snapshot(fresh_db) == after

    _run(fresh_db, "down")
    assert _snapshot(fresh_db) == before
    _run(fresh_db, "down")
    _run(fresh_db, "up")
    assert _snapshot(fresh_db) == after


def test_026_keeps_a_category_someone_already_changed(fresh_db, monkeypatch):  # noqa: F811
    _bad_rows(fresh_db, monkeypatch)
    fresh_db.execute("UPDATE products SET category = 'net' WHERE name LIKE 'Trojan%%'")
    _run(fresh_db, "up")
    assert _by_title(fresh_db)["Trojan Motive SCS225 Battery"][2] == "net"


def test_a_later_sighting_gives_an_unknown_product_its_brand(fresh_db, monkeypatch):  # noqa: F811
    item = product(1, [variant(10, "10.00"), variant(11, "11.00")], title="Spoon")
    item["vendor"] = ""
    run_shopify(monkeypatch, [item], _now() - timedelta(hours=7))
    brand = "SELECT b.name FROM products p JOIN brands b ON b.id = p.brand_id"
    assert rows(fresh_db, brand) == [("Unknown",)]
    slug = rows(fresh_db, "SELECT slug FROM products")

    item["vendor"] = "Acme"
    run_shopify(monkeypatch, [item], _now())

    assert rows(fresh_db, brand) == [("Acme",)]
    assert rows(fresh_db, "SELECT slug FROM products") == slug
