"""db/migrations/024: tackle_storage, tools and waders."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

from fpt.deals.detect import load_deal_rules, min_saving_cents  # noqa: E402
from fpt.store.backfill_categories import backfill  # noqa: E402
from tests.integration import _harness as h  # noqa: E402
from tests.integration._fresh_db import fresh_db, template_db  # noqa: E402,F401
from tests.integration._shopify import rows, run_shopify  # noqa: E402
from tests.integration.test_categories import (  # noqa: E402
    _as_before_classification,
    _item,
    _now,
    _published,
)

_MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"
_UP = (_MIGRATIONS / "024_category_storage_tools_waders.up.sql").read_text(encoding="utf-8")
_DOWN = (_MIGRATIONS / "024_category_storage_tools_waders.down.sql").read_text(encoding="utf-8")


def test_each_new_category_uses_its_own_minimum_saving_and_is_visible(fresh_db, monkeypatch):  # noqa: F811
    run_shopify(monkeypatch, [
        _item(1, "Tackle box", "", "6.00", "12.00"),            # saves $6, needs $5
        _item(2, "Small Tackle Box", "", "4.00", "8.00"),       # saves $4
        _item(3, "Fishing pliers", "", "4.00", "8.00"),         # saves $4, needs $3
        _item(4, "Mini Fishing Pliers", "", "2.00", "4.00"),    # saves $2
        _item(5, "Chest waders", "", "15.00", "30.00"),         # saves $15, needs $10
        _item(6, "Youth Chest Waders", "", "9.00", "18.00"),    # saves $9
    ], _now())

    published = _published(fresh_db)
    assert {name: d["category"] for name, d in published.items()} == {
        "Tackle box": "tackle_storage", "Fishing pliers": "tools", "Chest waders": "waders"}
    assert rows(fresh_db, "SELECT count(*) FROM products WHERE is_hidden") == [(0,)]
    rules = load_deal_rules()
    assert [min_saving_cents(rules, c) for c in ("tackle_storage", "tools", "waders")] == [
        500, 300, 1000]


def test_backfill_moves_other_rows_once_and_never_duplicates(fresh_db, monkeypatch):  # noqa: F811
    items = [_item(1, "Tackle box", ""), _item(2, "Fishing pliers", ""),
             _item(3, "Chest waders", "")]
    run_shopify(monkeypatch, items, _now() - timedelta(hours=12))
    _as_before_classification(fresh_db)
    # Another row already holds the waders key, so the move has to step aside.
    fresh_db.execute("""
        INSERT INTO products (slug, brand_id, name, model_key, category, origin)
        SELECT slug || '-twin', brand_id, name, model_key, 'waders', 'auto_created'
        FROM products WHERE name = 'Chest waders'
    """)

    first, second = backfill(fresh_db), backfill(fresh_db)
    run_shopify(monkeypatch, items, _now())

    assert (first.recategorised, second.recategorised) == (3, 0)
    assert rows(fresh_db, "SELECT category, original_category, is_hidden FROM products "
                          "WHERE original_category IS NOT NULL ORDER BY category") == [
        ("tackle_storage", "other", False), ("tools", "other", False), ("waders", "other", False)]
    assert rows(fresh_db, "SELECT count(*), count(DISTINCT model_key) FROM products") == [(4, 3 + 1)]
    assert rows(fresh_db, "SELECT count(*) FROM product_variants") == [(3,)]


def test_rerun_rollback_and_reapply(fresh_db):  # noqa: F811
    with fresh_db.cursor() as cur:
        cur.execute(_UP)
        brand_id = h.seed_brand(cur, "Schema 024")
        product_id, _ = h.seed_product_variant(
            cur, brand_id=brand_id, slug="s024", category="tools", model_key="s024",
            variant_key="v", label="s024",
        )
        with pytest.raises(psycopg.errors.RaiseException, match="1 product"):
            cur.execute(_DOWN)
        cur.execute("UPDATE products SET original_category = 'other' WHERE id = %s", (product_id,))
        cur.execute(_DOWN)
        cur.execute(_DOWN)
        cur.execute("SELECT category FROM products WHERE id = %s", (product_id,))
        assert cur.fetchone()[0] == "other"
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("UPDATE products SET category = 'waders' WHERE id = %s", (product_id,))
        cur.execute(_UP)
        cur.execute("UPDATE products SET category = 'waders' WHERE id = %s", (product_id,))
