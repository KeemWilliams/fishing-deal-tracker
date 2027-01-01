"""Price history and product files in the export, over committed rows in a
throwaway Postgres. Nothing here refreshes a materialized view: production
never does."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

import fpt.cli as cli_module
from fpt.export import queries, runner
from fpt.export.storage import LocalStorage

from ._fresh_db import fresh_db, template_db  # noqa: F401
from ._harness import (
    get_retailer_id,
    insert_deal,
    insert_observation,
    seed_brand,
    seed_crawl_task,
    seed_listing,
    seed_offer,
    seed_product_variant,
    seed_seller,
)

STORE = "fishingonline"
HOST = "https://www.fishingonline.com"
DISABLED = "tackle_warehouse"


class Catalog:
    def __init__(self, conn, store: str = STORE, host: str = HOST):
        self.cur = conn.cursor()
        self.host = host
        self.store = get_retailer_id(self.cur, store)
        self.brand = seed_brand(self.cur, f"Acme {store}")
        self.seller = seed_seller(
            self.cur, retailer_id=self.store, seller_key="first_party", seller_type="FIRST_PARTY"
        )
        self.task = seed_crawl_task(
            self.cur, retailer_id=self.store, kind="CONFIRM", page_type="PRODUCT",
            url=f"{host}/x", dedupe_key=f"seed-{store}",
        )

    def variant(self, slug: str, key: str = "a") -> int:
        return seed_product_variant(
            self.cur, brand_id=self.brand, slug=slug, category="rod", model_key=slug,
            variant_key=key, label=f"Size {key}",
        )[1]

    def offer(self, variant_id: int, sku: str, condition: str = "NEW", *, url: str | None = None,
              image: str | None = None) -> int:
        listing = seed_listing(
            self.cur, retailer_id=self.store, retailer_sku=sku, url=url or f"{self.host}/{sku}",
            title_raw=sku, variant_label_raw="", attributes_raw={}, attributes_norm={},
            gtin14=[], unit_count=None, variant_id=variant_id, variant_key_observed=None,
            match_status="manual",
        )
        if image:
            self.cur.execute("UPDATE listings SET image_url = %s WHERE id = %s", (image, listing))
        return seed_offer(
            self.cur, listing_id=listing, seller_id=self.seller, offer_key=sku, condition=condition
        )

    def seen(self, offer_id: int, price: int, *, days_ago: int = 0, minutes_ago: int = 1,
             quality: str = "OK") -> int:
        at = datetime.now(timezone.utc) - timedelta(days=days_ago, minutes=minutes_ago)
        return insert_observation(
            self.cur, offer_id=offer_id, crawl_task_id=self.task, task_kind="CONFIRM",
            observed_at=at, price_cents=price, on_clearance=False, availability="IN_STOCK",
            quality=quality, reasons=[] if quality == "OK" else ["large_move"],
        )

    def deal(self, offer_id: int, observation_id: int, price: int, discount_pct: float) -> str:
        deal_id = insert_deal(
            self.cur, offer_id=offer_id, rule="DEEP_DISCOUNT_CLAIMED", lane="CLAIMED",
            status="ACTIVE", detected_observation_id=observation_id,
            confirming_observation_id=observation_id, detected_via="PRODUCT_PAGE",
            price_cents=price, reference_kind="RETAILER_CLAIMED", reference_cents=price * 2,
            discount_pct=discount_pct, claimed_reference_kind="WAS",
            claimed_reference_cents=price * 2,
        )
        self.cur.execute("SELECT pub_id FROM deals WHERE id = %s", (deal_id,))
        return self.cur.fetchone()[0]

    def dealt(self, slug: str, discount_pct: float, price: int = 5000, **listing) -> int:
        """A product with one published deal. Returns the variant id."""
        variant = self.variant(slug)
        offer = self.offer(variant, f"{slug}-sku", **listing)
        self.deal(offer, self.seen(offer, price), price, discount_pct)
        return variant


def export(conn):
    return runner.build_export_documents(conn, generated_at=datetime.now(timezone.utc))


def history(products: dict, slug: str) -> list[tuple]:
    return [
        (p["date"], p["retailer_slug"], p["condition_group"], p["price_cents"])
        for v in products[slug]["variants"] for p in v["history"]
    ]


def test_history_is_there_without_refreshing_any_view(fresh_db):  # noqa: F811
    catalog = Catalog(fresh_db)
    catalog.dealt("rod-a", 55.0)
    _, _, products = export(fresh_db)
    assert [p[3] for p in history(products, "rod-a")] == [5000]


def test_history_is_the_lowest_of_each_offers_last_ok_price_per_day(fresh_db):  # noqa: F811
    catalog = Catalog(fresh_db)
    variant = catalog.variant("rod-a")
    first, second = catalog.offer(variant, "one"), catalog.offer(variant, "two")
    used = catalog.offer(variant, "used", "USED_GOOD")
    catalog.seen(first, 9000, days_ago=3, minutes_ago=2)  # replaced later that day
    catalog.seen(first, 8000, days_ago=3, minutes_ago=1)
    catalog.seen(second, 8500, days_ago=3)
    catalog.seen(used, 2000, days_ago=3)
    catalog.seen(first, 100, days_ago=2, quality="SUSPECT")
    catalog.seen(first, 7000, days_ago=100)  # outside the 90 days
    catalog.deal(first, catalog.seen(first, 5000), 5000, 55.0)

    _, _, products = export(fresh_db)

    points = history(products, "rod-a")
    assert [(p[2], p[3]) for p in points] == [("NEW", 8000), ("USED", 2000), ("NEW", 5000)]
    assert len({p[0] for p in points}) == 2


def test_second_tier_products_get_the_same_product_file(fresh_db, tmp_path):  # noqa: F811
    catalog = Catalog(fresh_db)
    catalog.dealt("rod-main", 55.0)
    variant = catalog.dealt("rod-second", 35.0)
    catalog.seen(catalog.offer(variant, "extra"), 6000)
    both = catalog.variant("rod-both", "a")
    for key, pct in (("a", 60.0), ("b", 40.0)):
        variant_id = both if key == "a" else catalog.variant("rod-both", "b")
        offer = catalog.offer(variant_id, f"both-{key}")
        catalog.deal(offer, catalog.seen(offer, 4000), 4000, pct)

    outcome = runner.run_export(fresh_db, LocalStorage(tmp_path))

    assert outcome.promoted, outcome.gate_failures
    files = sorted(p.stem for p in (tmp_path / "latest" / "products").glob("*.json"))
    assert files == ["rod-both", "rod-main", "rod-second"]
    assert outcome.counts["products"] == 3
    second = json.loads((tmp_path / "latest" / "products" / "rod-second.json").read_text())
    assert sorted(second) == ["brand", "category", "name", "slug", "variants"]
    assert len(second["variants"][0]["offers"]) == 2
    assert second["variants"][0]["history"]
    tier = json.loads((tmp_path / "latest" / "deals-30-49.json").read_text())
    assert second["variants"][0]["variant_pub_id"] in {d["variant_pub_id"] for d in tier["deals"]}


def test_private_captures_never_reach_the_public_files(fresh_db):  # noqa: F811
    """A guard on the boundary: captures live in their own two tables, and the
    export reads neither."""
    catalog = Catalog(fresh_db)
    catalog.dealt("rod-a", 55.0)
    capture = fresh_db.execute(
        """INSERT INTO page_captures (host, product_url, title_raw, current_price_cents,
               was_price_cents, captured_at, idempotency_key)
           VALUES ('scheels.com', 'https://www.scheels.com/p/secret', 'SECRETROD', 111, 999,
                   now(), 'k') RETURNING id""").fetchone()[0]
    fresh_db.execute(
        """INSERT INTO private_deals (capture_id, store_slug, product_url, title, category,
               price_cents, claimed_reference_cents, claimed_reference_kind, discount_pct,
               status, first_seen_at, last_seen_at)
           VALUES (%s, 'scheels', 'https://www.scheels.com/p/secret', 'SECRETROD', 'rod', 111,
                   999, 'WAS', 88, 'ACTIVE', now(), now())""", (capture,))

    public = json.dumps(export(fresh_db))

    assert "SECRETROD" not in public and "scheels" not in public


def test_offers_with_no_history_at_all_are_not_published(fresh_db, tmp_path, monkeypatch):  # noqa: F811
    catalog = Catalog(fresh_db)
    catalog.dealt("rod-a", 55.0)
    monkeypatch.setattr(queries, "fetch_variant_history", lambda conn, ids: [])

    outcome = runner.run_export(fresh_db, LocalStorage(tmp_path))

    assert not outcome.promoted
    assert "history" in " ".join(outcome.gate_failures)
    assert not (tmp_path / "latest").exists()


def test_a_failed_history_query_publishes_nothing(fresh_db, tmp_path, monkeypatch):  # noqa: F811
    catalog = Catalog(fresh_db)
    catalog.dealt("rod-a", 55.0)

    def broken(conn, ids):
        raise RuntimeError("no history")

    monkeypatch.setattr(queries, "fetch_variant_history", broken)
    with pytest.raises(RuntimeError):
        runner.run_export(fresh_db, LocalStorage(tmp_path))
    assert not (tmp_path / "latest").exists()


def test_the_export_command_alone_writes_history(fresh_db, tmp_path, monkeypatch):  # noqa: F811
    """What pages.yml does: `run.py export`, with no crawl before it."""
    Catalog(fresh_db).dealt("rod-a", 55.0)
    monkeypatch.setenv("EXPORT_STORAGE_BACKEND", "local")
    monkeypatch.setenv("EXPORT_LOCAL_DIR", str(tmp_path))

    assert cli_module.main(["export"]) == 0

    doc = json.loads((tmp_path / "latest" / "products" / "rod-a.json").read_text())
    assert doc["variants"][0]["history"]


def test_the_number_of_queries_does_not_grow_with_products(fresh_db):  # noqa: F811
    catalog = Catalog(fresh_db)
    catalog.dealt("rod-0", 55.0)

    def count() -> int:
        statements = []
        real = queries._fetch_all

        def counting(*args, **kwargs):
            statements.append(1)
            return real(*args, **kwargs)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(queries, "_fetch_all", counting)
            export(fresh_db)
        return len(statements)

    one = count()
    for i in range(1, 12):
        catalog.dealt(f"rod-{i}", 35.0 if i % 2 else 55.0)
    assert count() == one
