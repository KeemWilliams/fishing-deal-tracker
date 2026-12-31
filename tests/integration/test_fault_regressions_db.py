"""One focused test per fault that needs the database (faults 1, 3, 4, 6, 7, 9,
10), plus the check that every enabled store has a crawl page. Fault numbers are
from the clearance fix plan of 2026-12-30."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
import yaml

import fpt.cli as cli_module

from tests.integration._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import (
    CONFIG, FIXTURES, PAGES, REAL, SavedPages, export_deals, handle_of, saved_bodies,
    shopify_products, store_config, tick, two_runs,
)

def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


# --- fault 1: dead deals stay live -------------------------------------------

@pytest.mark.real_pages
def test_fault1_a_deal_not_seen_for_36_hours_is_not_published(fresh_db, monkeypatch):
    two_runs(monkeypatch, ["jackall"], hours_ago=(52, 40))
    two_runs(monkeypatch, ["discounttackle"])

    # Both stores produced a deal, so the assertion below cannot pass vacuously.
    stores_with_deals = {r[0] for r in _rows(fresh_db, """
        SELECT DISTINCT r.slug FROM deals d JOIN offers o ON o.id = d.offer_id
        JOIN listings l ON l.id = o.listing_id JOIN retailers r ON r.id = l.retailer_id
        WHERE d.confirmed_at IS NOT NULL""")}
    assert stores_with_deals == {"jackall", "discounttackle"}
    assert {d["retailer_slug"] for d in export_deals(fresh_db)} == {"discounttackle"}


def _without_variant_ids(product: dict) -> dict:
    """A collection row whose variants cannot be read, so the run has to fetch
    the product page. (A readable row no longer needs that fetch.)"""
    copy = json.loads(json.dumps(product))
    for variant in copy["variants"]:
        del variant["id"]
    return copy


# --- fault 3: the queue clock lags real time ---------------------------------

@pytest.mark.real_pages
def test_fault3_a_check_queued_in_a_run_is_done_in_that_run(fresh_db, monkeypatch):
    class Slow(SavedPages):
        def fetch(self, request, egress, user_agent, timeout_s):
            time.sleep(0.3)  # real requests take time
            self.at = datetime.now(timezone.utc)
            return super().fetch(request, egress, user_agent, timeout_s)

    product = shopify_products(PAGES["discounttackle"][1])[0]
    bodies = {PAGES["discounttackle"][0]:
              json.dumps({"products": [_without_variant_ids(product)]}).encode()}
    monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [store_config("discounttackle")])

    cli_module.run_tick(fetcher=Slow(bodies, datetime.now(timezone.utc)), resolver=RESOLVER,
                        sleep_fn=lambda s: None)

    assert _rows(fresh_db, "SELECT status FROM crawl_tasks WHERE kind = 'ENROLL'") == [("DONE",)]


# --- fault 4: the second look comes a day late -------------------------------

def test_fault4_every_crawl_page_is_due_again_at_the_next_scheduled_run(fresh_db):
    workflow = yaml.safe_load(
        (CONFIG.parent.parent / ".github" / "workflows" / "crawl.yml").read_text(encoding="utf-8"))
    crons = [entry["cron"].split() for entry in workflow[True]["schedule"]]  # YAML reads `on` as True
    minutes = sorted(int(hour) * 60 + int(minute) for minute, hour, *_ in crons)
    gaps = [(b - a) % 1440 or 1440 for a, b in zip(minutes, minutes[1:] + minutes[:1])]

    longest_interval = _rows(fresh_db, "SELECT max(interval_minutes) FROM discovery_pages WHERE enabled")[0][0]
    assert min(gaps) >= longest_interval, (gaps, longest_interval)


def test_fault4_a_listing_deal_publishes_on_first_sight(fresh_db, monkeypatch):
    now = datetime.now(timezone.utc)
    tick(monkeypatch, ["jackall"], SavedPages(saved_bodies(["jackall"]), now))
    assert export_deals(fresh_db)


@pytest.mark.real_pages
def test_fault4_a_product_page_deal_survives_runs_12_hours_apart(fresh_db, monkeypatch):
    product = _kastmaster()
    for variant in product["variants"]:
        variant["price"], variant["compare_at_price"] = "20.00", "50.00"  # 60% and $30 off
    now = datetime.now(timezone.utc)
    _product_page_run(monkeypatch, product, now - timedelta(hours=12))
    assert _rows(fresh_db, "SELECT count(*) FROM deals")[0][0] > 0, "no candidate to lose"
    _product_page_run(monkeypatch, product, now)
    assert export_deals(fresh_db)


# --- fault 6: Sportsman's Guide never publishes ------------------------------

def _guide_page(was: str) -> dict[str, bytes]:
    """The real grid, with the reel's was-price changed from $89.99."""
    key, path = PAGES["sportsmans_guide"]
    body = path.read_bytes()
    assert b"$89.99" in body
    return {key: body.replace(b"$89.99", was.encode())}


def test_fault6_a_half_price_sportsmans_guide_item_publishes(fresh_db, monkeypatch):
    two_runs(monkeypatch, ["sportsmans_guide"], bodies=_guide_page("$139.99"))
    assert [d["price_cents"] for d in export_deals(fresh_db)] == [5999]


def test_fault6_old_sale_prices_are_not_a_regular_price(fresh_db, monkeypatch):
    """The live database holds weeks of this grid's sale price, stored as if it
    were off clearance. That history must not become the reference price."""
    now = datetime.now(timezone.utc)
    early = SavedPages(_guide_page("$79.99"), now - timedelta(hours=12))  # 25%: no deal yet
    tick(monkeypatch, ["sportsmans_guide"], early)
    fresh_db.execute("""
        INSERT INTO price_observations (offer_id, crawl_task_id, task_kind, observed_at,
            observed_date_et, price_cents, on_clearance, availability, quality,
            adapter_version, snapshot_ref)
        SELECT offer_id, crawl_task_id, task_kind, observed_at - make_interval(days => d),
            observed_date_et - d, price_cents, false, availability, quality,
            adapter_version, snapshot_ref
        FROM price_observations, generate_series(1, 40) d""")

    tick(monkeypatch, ["sportsmans_guide"], SavedPages(_guide_page("$139.99"), now))

    assert [d["price_cents"] for d in export_deals(fresh_db)] == [5999]


def test_fault6_guard_a_smaller_saving_never_publishes(fresh_db, monkeypatch):
    two_runs(monkeypatch, ["sportsmans_guide"], bodies=_guide_page("$79.99"))  # 25% off
    assert export_deals(fresh_db) == []


# --- fault 7: only 30 items read per Shopify store ---------------------------

@pytest.mark.real_pages
def test_fault7_a_full_shopify_page_is_followed_by_the_next(fresh_db, monkeypatch):
    key = PAGES["discounttackle"][0]
    full = (REAL / "shopify_tackleaddict_250.json").read_bytes()
    assert len(json.loads(full)["products"]) == 250
    second = PAGES["fishingonline"][1].read_bytes()
    fetcher = SavedPages({key: full}, datetime.now(timezone.utc), later_pages={(key, 2): second})

    tick(monkeypatch, ["discounttackle"], fetcher)

    listing = [u for u in fetcher.requested if "products.json" in u]
    assert "limit=250" in listing[0], listing
    assert any("page=2" in u for u in listing), listing


# --- fault 9: wrong names, no categories -------------------------------------

def _product_js(product: dict) -> bytes:
    """Shopify's /products/<handle>.js shape (integer cents) for a listing product."""
    def cents(value):
        return int(round(float(value) * 100)) if value else None

    return json.dumps({**product, "variants": [
        {**v, "price": cents(v["price"]), "compare_at_price": cents(v["compare_at_price"]),
         "public_title": v["title"]}
        for v in product["variants"]]}).encode()


def _kastmaster() -> dict:
    product = next(p for p in shopify_products(PAGES["discounttackle"][1])
                   if p["title"] == "Acme Kastmaster DT")
    skus = [v["sku"] for v in product["variants"]]
    assert all(skus) and len(set(skus)) == len(skus) == 8
    return product


def _listing(products) -> bytes:
    return json.dumps({"products": products}).encode()


def _product_page_run(monkeypatch, product, at):
    """A run that cannot read variants off the grid, so it fetches the product page."""
    handle = product["handle"]
    fetcher = SavedPages({
        PAGES["discounttackle"][0]: _listing([_without_variant_ids(product)]),
        f"discounttackle.com/products/{handle}.js": _product_js(product),
    }, at)
    tick(monkeypatch, ["discounttackle"], fetcher)


@pytest.mark.real_pages
def test_fault9_a_product_is_named_with_the_store_title(fresh_db, monkeypatch):
    product = _kastmaster()
    _product_page_run(monkeypatch, product, datetime.now(timezone.utc))
    names = {r[0] for r in _rows(fresh_db, "SELECT name FROM products")}
    assert names == {product["title"]}


# --- fault 10: duplicate offers ----------------------------------------------

@pytest.mark.real_pages
def test_fault10_grid_and_product_page_share_one_identity_per_variant(fresh_db, monkeypatch):
    product = _kastmaster()
    now = datetime.now(timezone.utc)
    _product_page_run(monkeypatch, product, now - timedelta(hours=12))
    # Next run: all variants one price, so the grid row is read directly.
    tick(monkeypatch, ["discounttackle"],
         SavedPages({PAGES["discounttackle"][0]: _listing([product])}, now))

    offers = _rows(fresh_db, """
        SELECT count(*) FROM offers o JOIN listings l ON l.id = o.listing_id
        WHERE l.url LIKE %s""", (f"%/products/{product['handle']}",))[0][0]
    assert offers == len(product["variants"])


# --- config: every enabled store has a crawl page ----------------------------

def _enabled_without_crawl_page(conn) -> set[str]:
    retailers = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["retailers"]
    enabled = {r["slug"] for r in retailers if r["enabled"]}
    with_page = {r[0] for r in _rows(conn, """
        SELECT r.slug FROM retailers r JOIN discovery_pages p ON p.retailer_id = r.id
        WHERE p.enabled""")}
    return enabled - with_page


def test_every_enabled_store_has_a_crawl_page(fresh_db):
    assert _enabled_without_crawl_page(fresh_db) == set()
