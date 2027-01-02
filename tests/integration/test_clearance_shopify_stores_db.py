"""The four clearance stores through two real ticks and the export, and migration
023 applied from the migrations and re-run."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._paused import unpause
from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import export_deals, export_second_tier_deals, two_runs

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
KEYS = {
    "fishermenssource": "fishermenssource.com/collections/deals-of-the-week-under-5/products.json",
    "thornebros": "www.thornebros.com/collections/end-of-line-deals/products.json",
    "mossycreek": "mossycreekflyfishing.com/collections/sale/products.json",
    "paddleva": "paddleva.com/collections/clearance/products.json",
}


def _counts(conn):
    slugs = list(KEYS)
    return conn.execute(
        "SELECT (SELECT count(*) FROM retailers WHERE slug = ANY(%s)), "
        "(SELECT count(*) FROM discovery_pages p JOIN retailers r ON r.id = p.retailer_id "
        " WHERE r.slug = ANY(%s) AND p.category_hint = 'other' AND p.enabled)",
        (slugs, slugs)).fetchone()


def test_migration_023_is_idempotent(fresh_db):
    assert _counts(fresh_db) == (4, 4)
    rerun = subprocess.run([sys.executable, str(ROOT / "deploy" / "migrate.py")],
                           env=os.environ.copy(), capture_output=True, text=True)
    assert rerun.returncode == 0 and "nothing to apply" in rerun.stdout, rerun.stderr
    sql = ROOT / "db" / "migrations" / "023_seed_clearance_shopify_stores.up.sql"
    fresh_db.execute(sql.read_text(encoding="utf-8"))
    assert _counts(fresh_db) == (4, 4)


def test_each_store_publishes_its_deals(fresh_db, monkeypatch):
    unpause(monkeypatch)
    bodies = {key: (FIXTURES / slug / "collection.json").read_bytes()
              for slug, key in KEYS.items()}
    summaries = two_runs(monkeypatch, list(KEYS), bodies=bodies)

    for summary in summaries:
        assert {r["slug"]: r["pages"][0]["outcome"] for r in summary["retailers"]} == {
            slug: "OK" for slug in KEYS}
    main, second = export_deals(fresh_db), export_second_tier_deals(fresh_db)
    # One item per store is 50%+ off, one is 30-49.99%, one has no was-price.
    assert sorted(d["retailer_slug"] for d in main) == sorted(KEYS)
    assert sorted(d["retailer_slug"] for d in second) == sorted(KEYS)
    assert all(d["claimed_reference"]["cents"] > d["price_cents"] for d in main + second)
