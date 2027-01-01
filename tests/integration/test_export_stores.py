"""Which stores the public files may name, and what happens to a bad URL."""

from __future__ import annotations

import json
import logging

import pytest

from fpt.cli import CONFIG_DIR, _enabled_retailers, _load_yaml
from fpt.export import runner
from fpt.export.storage import LocalStorage

from ._fresh_db import fresh_db, template_db  # noqa: F401
from .test_export_history import DISABLED, Catalog, export

DISABLED_HOST = "https://www.tacklewarehouse.com"
BAD = "https://evil.example/x"


def disabled_stores() -> list[dict]:
    stores = _load_yaml(CONFIG_DIR / "retailers.yaml")["retailers"]
    return [s for s in stores if not s.get("enabled")]


def published(tmp_path) -> str:
    return "".join(p.read_text() for p in (tmp_path / "latest").rglob("*.json"))


def run(conn, tmp_path):
    return runner.run_export(conn, LocalStorage(tmp_path))


def test_a_disabled_store_is_in_no_public_file(fresh_db, tmp_path):  # noqa: F811
    catalog = Catalog(fresh_db)
    variant = catalog.dealt("rod-shared", 55.0)
    old = Catalog(fresh_db, DISABLED, DISABLED_HOST)
    # Old prices and a still ACTIVE deal from a store since switched off.
    offer = old.offer(variant, "old-shared")
    old.seen(offer, 111, days_ago=5)
    old.deal(offer, old.seen(offer, 222), 222, 60.0)
    old.dealt("rod-old-only", 35.0)
    old.brand = catalog.brand  # a second size of the same product
    other = old.variant("rod-shared", "z")
    old.seen(old.offer(other, "old-size"), 333)

    outcome = run(fresh_db, tmp_path)

    assert outcome.promoted, outcome.gate_failures
    everything = published(tmp_path)
    for store in disabled_stores():
        assert f'"{store["slug"]}"' not in everything, store["slug"]
        assert store["name"] not in everything
    assert "tacklewarehouse" not in everything
    doc = json.loads((tmp_path / "latest" / "products" / "rod-shared.json").read_text())
    assert [v["label"] for v in doc["variants"]] == ["Size a"]
    assert {p["price_cents"] for p in doc["variants"][0]["history"]} == {5000}
    assert not (tmp_path / "latest" / "products" / "rod-old-only.json").exists()
    assert outcome.counts == {
        "products": 1, "offers_tracked": 1, "verified_deals": 0, "claimed_deals": 1, "used_deals": 0,
    }


def test_meta_lists_exactly_the_enabled_stores(fresh_db):  # noqa: F811
    # The database has every store switched on; the config decides.
    fresh_db.execute("UPDATE retailers SET enabled = true")
    fresh_db.execute("DELETE FROM discovery_pages WHERE retailer_id = "
                     "(SELECT id FROM retailers WHERE slug = 'penn')")
    fresh_db.execute("UPDATE retailers SET enabled = false WHERE slug = 'penn'")

    meta, _, _ = export(fresh_db)

    rows = {r["slug"]: r for r in meta["retailers"]}
    assert set(rows) == {r["slug"] for r in _enabled_retailers()}
    assert rows["penn"]["stale"] is True
    assert rows["penn"]["last_successful_fetch_at"] is None


def test_an_enabled_store_with_no_database_row_is_still_listed(fresh_db):  # noqa: F811
    fresh_db.execute("UPDATE retailers SET slug = 'renamed-away' WHERE slug = 'paddleva'")

    meta, _, _ = export(fresh_db)

    row = next(r for r in meta["retailers"] if r["slug"] == "paddleva")
    assert row["name"] == "Appomattox River Company"
    assert (row["stale"], row["last_successful_fetch_at"]) == (True, None)


def many(catalog, count: int) -> None:
    for i in range(count):
        catalog.dealt(f"good-{i}", 55.0 if i % 2 else 35.0)


def test_one_bad_deal_url_drops_that_deal_and_publishes_the_rest(
    fresh_db, tmp_path, caplog  # noqa: F811
):
    catalog = Catalog(fresh_db)
    many(catalog, 39)
    catalog.dealt("rod-bad", 55.0, url=BAD)

    with caplog.at_level(logging.WARNING):
        outcome = run(fresh_db, tmp_path)

    assert outcome.promoted, outcome.gate_failures
    assert outcome.dropped == {"deals": 1, "products": 0, "offers": 0, "images": 0}
    assert "evil.example" not in published(tmp_path)
    assert outcome.counts["products"] == 39
    assert not (tmp_path / "latest" / "products" / "rod-bad.json").exists()
    assert "deals=1" in caplog.text and "evil.example" not in caplog.text


def test_a_bad_offer_url_drops_only_that_offer(fresh_db, tmp_path):  # noqa: F811
    catalog = Catalog(fresh_db)
    many(catalog, 30)
    variant = catalog.dealt("rod-a", 55.0)
    catalog.seen(catalog.offer(variant, "bad", url=BAD), 6000)

    outcome = run(fresh_db, tmp_path)

    assert outcome.promoted, outcome.gate_failures
    assert outcome.dropped["offers"] == 1
    assert "evil.example" not in published(tmp_path)
    doc = json.loads((tmp_path / "latest" / "products" / "rod-a.json").read_text())
    assert len(doc["variants"][0]["offers"]) == 1


@pytest.mark.parametrize("image", [
    "https://evil.example/p.jpg",
    "https://cdn.shopify.com:8443/p.jpg",
    "https://user@cdn.shopify.com/p.jpg",
], ids=["unlisted-host", "port", "credentials"])
def test_an_unsafe_image_is_removed_and_the_deal_kept(fresh_db, tmp_path, image):  # noqa: F811
    Catalog(fresh_db).dealt("rod-a", 55.0, image=image)

    outcome = run(fresh_db, tmp_path)

    assert outcome.promoted, outcome.gate_failures
    assert image not in published(tmp_path)
    assert outcome.dropped["images"] == 2  # the deal card and the product offer
    feed = json.loads((tmp_path / "latest" / "deals.json").read_text())
    assert feed["deals"][0]["image_url"] is None


def test_a_store_image_is_kept(fresh_db, tmp_path):  # noqa: F811
    Catalog(fresh_db).dealt("rod-a", 55.0, image="https://cdn.shopify.com/s/p.jpg")

    assert run(fresh_db, tmp_path).dropped["images"] == 0
    assert "https://cdn.shopify.com/s/p.jpg" in published(tmp_path)


def test_a_product_that_fails_the_schema_is_dropped_with_its_deal(fresh_db, tmp_path):  # noqa: F811
    catalog = Catalog(fresh_db)
    many(catalog, 30)
    catalog.dealt("rod-odd", 55.0)
    catalog.cur.execute("UPDATE product_variants SET label = '' WHERE product_id = "
                        "(SELECT id FROM products WHERE slug = 'rod-odd')")

    outcome = run(fresh_db, tmp_path)

    assert outcome.promoted, outcome.gate_failures
    assert "rod-odd" not in published(tmp_path)


def test_more_than_a_small_share_dropped_publishes_nothing(fresh_db, tmp_path):  # noqa: F811
    catalog = Catalog(fresh_db)
    many(catalog, 18)
    catalog.dealt("rod-bad-1", 55.0, url=BAD)
    catalog.dealt("rod-bad-2", 55.0, url=BAD)  # 2 of 20 is 10%

    outcome = run(fresh_db, tmp_path)

    assert not outcome.promoted
    assert "dropped" in " ".join(outcome.gate_failures)
    assert not (tmp_path / "latest").exists()


def test_dropping_the_only_deal_publishes_nothing(fresh_db, tmp_path):  # noqa: F811
    Catalog(fresh_db).dealt("rod-bad", 55.0, url=BAD)

    outcome = run(fresh_db, tmp_path)

    assert not outcome.promoted
    assert not (tmp_path / "latest").exists()


def test_disabled_constant_really_is_disabled():
    assert DISABLED not in {r["slug"] for r in _enabled_retailers()}
