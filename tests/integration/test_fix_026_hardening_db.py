"""Migration 026 against a second run, a down, and the backfill; and the slug
both creation paths give a long title."""

from __future__ import annotations

from pathlib import Path

from fpt.store import catalog, listings, variant_batch
from fpt.store.backfill_categories import backfill
from tests._targets_026 import TARGETS
from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._shopify import rows

_MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"


def _run(conn, direction: str) -> None:
    sql = (_MIGRATIONS / f"026_fix_names_brands_categories.{direction}.sql").read_text("utf-8")
    with conn.transaction():
        conn.execute(sql)


def _add(conn, sku, *, name, category, title=None, url=None, label=None, brand="Acme",
         model_key=None, slug=None) -> int:
    cur = conn.cursor()
    brand_id = catalog.get_or_create_brand(cur, brand)
    with conn.transaction():
        product_id = catalog.get_or_create_product(
            cur, brand_id=brand_id, category=category, model_key=model_key or sku, name=name)
        variant_id = catalog.get_or_create_variant(
            cur, product_id=product_id, variant_key=sku, label=label or name, attributes={},
            unit_count=None, gtin14=[])
    retailer_id = rows(conn, "SELECT id FROM retailers ORDER BY id LIMIT 1")[0][0]
    listings.upsert_listing(
        cur, retailer_id=retailer_id, retailer_sku=sku, retailer_product_code=None,
        url=url or "https://example.test/p", title_raw=title or name, brand_raw=brand,
        model_raw=None, variant_label_raw="", attributes_raw={}, attributes_norm={},
        variant_key_observed=sku, gtin14=[], mpn_raw=None, unit_count=None,
        variant_id=variant_id, match_status="auto_created")
    if slug:
        conn.execute("UPDATE products SET slug = %s WHERE id = %s", (slug, product_id))
    return product_id


def _categories(conn) -> dict[str, str]:
    return dict(rows(conn, "SELECT slug, category FROM products"))


def test_backfill_keeps_all_30_categories(fresh_db):  # noqa: F811
    for i, t in enumerate(TARGETS):
        _add(fresh_db, f"s{i}", name=t.title, category=t.wrong, url=t.url, slug=t.slug)
        # The same product with a page that says nothing about its kind.
        fresh_db.execute("UPDATE listings SET url = 'https://example.test/p' "
                         "WHERE retailer_sku = %s AND %s", (f"s{i}", i % 2 == 0))
    _run(fresh_db, "up")
    wanted = {t.slug: t.right for t in TARGETS}
    assert _categories(fresh_db) == wanted

    backfill(fresh_db)
    backfill(fresh_db)

    assert _categories(fresh_db) == wanted


def test_backfill_keeps_a_category_the_title_would_not_give(fresh_db):  # noqa: F811
    t = next(t for t in TARGETS if t.title == "DUNKLE")
    _add(fresh_db, "d", name="Frabill Landing Net", category=t.wrong, slug=t.slug)
    _run(fresh_db, "up")
    backfill(fresh_db)
    assert _categories(fresh_db) == {t.slug: t.right}


def test_a_default_title_label_does_not_rename_on_the_second_run(fresh_db):  # noqa: F811
    _add(fresh_db, "g", name="Good Name", category="rod", title="Good Name Listing",
         label="default title")
    _run(fresh_db, "up")
    first = rows(fresh_db, "SELECT name FROM products"), rows(fresh_db, "SELECT label FROM product_variants")
    _run(fresh_db, "up")
    assert (rows(fresh_db, "SELECT name FROM products"),
            rows(fresh_db, "SELECT label FROM product_variants")) == first
    assert first == ([("Good Name",)], [("Good Name",)])


def test_down_keeps_the_backup_and_reports_a_taken_model_key(fresh_db):  # noqa: F811
    t = next(t for t in TARGETS if t.title == "DUNKLE")
    moved = _add(fresh_db, "d", name=t.title, category=t.wrong, slug=t.slug, model_key="dunkle")
    _run(fresh_db, "up")
    # Another product stored since under the key the moved one had.
    newer = rows(fresh_db, "INSERT INTO products (slug, brand_id, name, model_key, category, origin) "
                 "SELECT 'newer', brand_id, 'Newer', 'dunkle', %s, 'manual' FROM products "
                 "WHERE id = %s RETURNING id", (t.wrong, moved))[0][0]
    notices: list[str] = []
    fresh_db.add_notice_handler(lambda n: notices.append(n.message_primary))

    _run(fresh_db, "down")

    assert rows(fresh_db, "SELECT id, category, model_key FROM products ORDER BY id") == [
        (moved, t.wrong, f"dunkle-p{moved}"), (newer, t.wrong, "dunkle")]
    assert any(str(moved) in n and "model_key" in n for n in notices)
    assert rows(fresh_db, "SELECT product_id FROM products_before_026") == [(moved,)]
    assert rows(fresh_db, "SELECT count(*) FROM variant_labels_before_026") == [(0,)]
    _run(fresh_db, "down")
    _run(fresh_db, "up")
    assert _categories(fresh_db)[t.slug] == t.right


def test_both_creation_paths_give_a_long_title_the_same_short_slug(fresh_db):  # noqa: F811
    name = " ".join(["Stainless"] * 40)
    cur = fresh_db.cursor()
    brand_id = catalog.get_or_create_brand(cur, "Acme")
    with fresh_db.transaction():
        one = catalog.get_or_create_product(
            cur, brand_id=brand_id, category="rod", model_key="long", name=name)
    slug = rows(fresh_db, "SELECT slug FROM products WHERE id = %s", (one,))[0][0]
    fresh_db.execute("DELETE FROM products WHERE id = %s", (one,))
    with fresh_db.transaction():
        variant_batch._upsert_products(cur, {(brand_id, "rod", "long"): name})
    assert rows(fresh_db, "SELECT slug FROM products") == [(slug,)]
    assert len(slug) <= 120
