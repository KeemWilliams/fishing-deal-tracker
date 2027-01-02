"""Mud Hole through two real ticks and the export, and migration 027 re-run and rolled back."""

from __future__ import annotations

from pathlib import Path

from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import (
    export_deals, export_second_tier_deals, handle_of, two_runs,
)

ROOT = Path(__file__).resolve().parents[2]
KEY = "mudhole.com/collections/clearance/products.json"


def _counts(conn):
    return conn.execute(
        "SELECT (SELECT count(*) FROM retailers WHERE slug = 'mudhole'), "
        "(SELECT count(*) FROM discovery_pages p JOIN retailers r ON r.id = p.retailer_id "
        " WHERE r.slug = 'mudhole' AND p.category_hint = 'other')").fetchone()


def _enabled(conn):
    return conn.execute(
        "SELECT r.enabled, p.enabled FROM retailers r "
        "JOIN discovery_pages p ON p.retailer_id = r.id WHERE r.slug = 'mudhole'").fetchall()


def _history(conn):
    return conn.execute(
        "SELECT (SELECT count(*) FROM listings), (SELECT count(*) FROM offers), "
        "(SELECT count(*) FROM price_observations), (SELECT count(*) FROM deals)").fetchone()


def _run_sql(conn, name):
    conn.execute((ROOT / "db" / "migrations" / name).read_text(encoding="utf-8"))


def test_migration_027_is_idempotent(fresh_db):  # noqa: F811
    assert _counts(fresh_db) == (1, 1)
    _run_sql(fresh_db, "027_seed_mudhole.up.sql")
    assert _counts(fresh_db) == (1, 1)


def test_rollback_after_a_crawl_disables_and_keeps_history(fresh_db, monkeypatch):  # noqa: F811
    body = (ROOT / "tests" / "fixtures" / "mudhole" / "collection.json").read_bytes()
    two_runs(monkeypatch, ["mudhole"], bodies={KEY: body})
    before = _history(fresh_db)
    assert all(before)

    _run_sql(fresh_db, "027_seed_mudhole.down.sql")
    _run_sql(fresh_db, "027_seed_mudhole.down.sql")

    assert _enabled(fresh_db) == [(False, False)]
    assert _history(fresh_db) == before


def test_rod_parts_are_not_rods_and_clothing_stays_hidden(fresh_db, monkeypatch):  # noqa: F811
    body = (ROOT / "tests" / "fixtures" / "mudhole" / "collection.json").read_bytes()
    two_runs(monkeypatch, ["mudhole"], bodies={KEY: body})

    deals = export_deals(fresh_db) + export_second_tier_deals(fresh_db)

    # The $1.80 saving on the single guide is under the floor; the hat and skort
    # are clothing.
    assert {handle_of(d): d["category"] for d in deals} == {
        "sample-maker-guide-set": "other",
        "sample-maker-heavy-butt-cap": "other",
        "sample-maker-spinning-rod-blank": "other",
        "sample-maker-casting-rod": "rod",
        "sample-maker-fly-rod-wrapping-thread": "other",
    }
