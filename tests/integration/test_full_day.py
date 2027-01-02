"""One offline day from saved store pages to the published feed: two runs 12
hours apart, then the export."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest

from fpt.export import runner
from fpt.export.storage import LocalStorage

from tests._paused import unpause
from tests.integration._fresh_db import template_db  # noqa: F401
from tests.integration._offline_day import (
    PAGES, private_db, export_deals, export_second_tier_deals, handle_of, shopify_products,
    store_config, two_runs,
)

pytestmark = pytest.mark.real_pages

STORES = list(PAGES)


@pytest.fixture(autouse=True)
def _paused_stores_on(monkeypatch):
    unpause(monkeypatch)


@pytest.fixture(scope="module")
def day(template_db):
    """The day runs once; every test below reads its result."""
    with pytest.MonkeyPatch.context() as monkeypatch, private_db(template_db, monkeypatch) as conn:
        unpause(monkeypatch)
        summaries = two_runs(monkeypatch, STORES)
        yield {"summaries": summaries, "deals": export_deals(conn),
               "second": export_second_tier_deals(conn), "conn": conn}


def _by_store(deals):
    found: dict[str, list[dict]] = {}
    for d in deals:
        found.setdefault(d["retailer_slug"], []).append(d)
    return found


def _source_products(slug):
    return {p["handle"]: p for p in shopify_products(PAGES[slug][1])}


def test_each_run_reads_every_store_page_that_is_not_broken(day):
    for summary in day["summaries"]:
        outcomes = {r["slug"]: r["pages"][0]["outcome"] for r in summary["retailers"]}
        for slug in ("discounttackle", "fishingonline", "jackall", "sportsmans_guide"):
            assert outcomes[slug] == "OK", outcomes


def test_deals_per_store(day):
    found = _by_store(day["deals"])
    for slug in ("discounttackle", "jackall"):
        assert found.get(slug), f"no deal published for {slug}"
    # What fishingonline has at 50%+ is tackle saving under $10, which the
    # lower minimum for baits, line and terminal gear lets through.
    assert found.get("fishingonline")
    assert all(d["category"] in ("soft_bait", "hard_bait", "line", "terminal")
               and d["claimed_reference"]["cents"] - d["price_cents"] < 1000
               for d in found["fishingonline"])
    assert _by_store(day["second"]).get("fishingonline")
    assert {handle_of(d) for d in found["jackall"]} <= set(_source_products("jackall"))


def test_every_published_deal_is_recent_linked_and_arithmetically_true(day):
    deals = day["deals"]
    assert deals
    assert len({d["deal_id"] for d in deals}) == len(deals)
    now = datetime.now(timezone.utc)
    for d in deals:
        seen = datetime.fromisoformat(d["last_confirmed_at"].replace("Z", "+00:00"))
        assert now - seen < timedelta(hours=36), d
        url = urlsplit(d["retailer_url"])
        assert url.scheme == "https", d
        assert url.hostname in store_config(d["retailer_slug"])["allowed_hosts"], d
        reference = (d["reference"] or d["claimed_reference"])["cents"]
        assert 0 < d["price_cents"] < reference, d
        assert d["discount_pct"] == pytest.approx(100 * (1 - d["price_cents"] / reference), abs=0.01)
        assert d["discount_pct"] >= 30, d


def test_published_name_and_link_match_the_store_listing(day):
    checked = 0
    for slug in ("discounttackle", "fishingonline", "jackall"):
        source = _source_products(slug)
        for d in _by_store(day["deals"]).get(slug, []):
            assert handle_of(d) in source, d["retailer_url"]
            assert d["product_name"] == source[handle_of(d)]["title"]
            checked += 1
    assert checked


def test_export_writes_the_same_deals_to_the_published_feed(day, tmp_path):
    outcome = runner.run_export(day["conn"], LocalStorage(base_dir=str(tmp_path)))
    assert outcome.promoted, outcome.gate_failures
    published = (tmp_path / "latest" / "deals.json").read_text(encoding="utf-8")
    for d in day["deals"]:
        assert d["deal_id"] in published


def test_nothing_sold_out_is_published(day):
    sold_out = set()
    for slug in ("discounttackle", "fishingonline"):
        sold_out |= {h for h, p in _source_products(slug).items()
                     if not any(v["available"] for v in p["variants"])}
    assert sold_out, "fixture must contain sold-out products"
    published = day["deals"] + day["second"]
    assert sorted(sold_out & {handle_of(d) for d in published}) == []


def test_no_clothing_is_published(day):
    clothing = {h for h, p in _source_products("discounttackle").items()
                if p["product_type"] == "Shirts & Tops"}
    assert clothing, "fixture must contain clothing"
    assert sorted(clothing & {handle_of(d) for d in day["deals"]}) == []


def test_published_deals_carry_a_real_category(day):
    assert {d["category"] for d in day["deals"]} - {"other"}


def test_sportsmans_warehouse_has_its_half_price_reel(day):
    deals = _by_store(day["deals"]).get("sportsmans_warehouse", [])
    assert "p311206" in {handle_of(d) for d in deals}  # $19.77, was $39.99
