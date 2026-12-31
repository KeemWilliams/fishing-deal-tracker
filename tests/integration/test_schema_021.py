"""db/migrations/021: categories, hide flag, photo, discount tier."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

from fpt.deals.detect import load_deal_rules  # noqa: E402
from tests.integration import _harness as h  # noqa: E402
from tests.integration._fresh_db import fresh_db, template_db  # noqa: E402,F401

_MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"
_UP = (_MIGRATIONS / "021_category_hidden_image_tier.up.sql").read_text(encoding="utf-8")
_DOWN = (_MIGRATIONS / "021_category_hidden_image_tier.down.sql").read_text(encoding="utf-8")
_DOWN_024 = (_MIGRATIONS / "024_category_storage_tools_waders.down.sql").read_text(encoding="utf-8")

_CATEGORIES = (
    "rod", "reel", "combo", "line", "soft_bait", "hard_bait", "terminal",
    "net", "electronics", "kayak", "apparel", "other", "tackle_storage", "tools", "waders",
)


def _product(cur, category: str, slug: str) -> tuple[int, int]:
    brand_id = h.seed_brand(cur, "Schema 021")
    return h.seed_product_variant(
        cur, brand_id=brand_id, slug=slug, category=category, model_key=slug,
        variant_key="v", label=slug,
    )


def _offer(cur, sku: str) -> int:
    cur.execute("SELECT id FROM retailers WHERE slug = 'academy'")
    retailer_id = cur.fetchone()[0]
    _, variant_id = _product(cur, "rod", sku)
    listing_id = h.seed_listing(
        cur, retailer_id=retailer_id, retailer_sku=sku, url=f"https://example.com/{sku}",
        title_raw=sku, variant_label_raw=sku, attributes_raw={}, attributes_norm={},
        gtin14=[], unit_count=None, variant_id=variant_id, variant_key_observed="v",
    )
    seller_id = h.seed_seller(cur, retailer_id=retailer_id, seller_key="academy", seller_type="FIRST_PARTY")
    return h.seed_offer(cur, listing_id=listing_id, seller_id=seller_id, offer_key="k", condition="NEW")


def test_every_category_is_accepted_and_unknown_is_not(db):
    with db.cursor() as cur:
        for category in _CATEGORIES:
            _product(cur, category, f"s021-{category}")
        with pytest.raises(psycopg.errors.CheckViolation):
            _product(cur, "boat", "s021-boat")


def test_new_columns_default_to_visible_with_no_photo(db):
    with db.cursor() as cur:
        offer_id = _offer(cur, "s021-defaults")
        cur.execute(
            "SELECT p.is_hidden, p.original_name, p.original_category, l.image_url "
            "FROM offers o JOIN listings l ON l.id = o.listing_id "
            "JOIN product_variants pv ON pv.id = l.variant_id "
            "JOIN products p ON p.id = pv.product_id WHERE o.id = %s",
            (offer_id,),
        )
        assert cur.fetchone() == (False, None, None, None)


@pytest.mark.parametrize("bad", ["", "http://cdn.example.com/a.jpg", "javascript:alert(1)"])
def test_image_url_must_be_https(db, bad):
    with db.cursor() as cur:
        _offer(cur, "s021-image")
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("UPDATE listings SET image_url = %s WHERE retailer_sku = 's021-image'", (bad,))


def test_discount_tier_follows_the_configured_thresholds_as_the_job_role(db):
    rules = load_deal_rules()
    main, second = rules["min_discount_pct"], rules["second_tier_min_discount_pct"]
    cases = [
        (main, "MAIN"), (main - 0.01, "SECOND"), (second, "SECOND"), (second - 0.01, None),
    ]
    with db.cursor() as cur:
        offers = [_offer(cur, f"s021-tier-{i}") for i in range(len(cases))]
        cur.execute("SET LOCAL ROLE fpt_job")
        for offer_id, (pct, expected) in zip(offers, cases):
            task_id = h.seed_crawl_task(
                cur, retailer_id=_retailer_of(cur, offer_id), kind="DISCOVERY",
                page_type="CLEARANCE_LISTING", url="https://example.com/s",
                dedupe_key=f"s021-{offer_id}",
            )
            observation_id = h.insert_observation(
                cur, offer_id=offer_id, crawl_task_id=task_id, task_kind="DISCOVERY",
                observed_at=datetime.now(timezone.utc), price_cents=100, on_clearance=True,
                availability="IN_STOCK", quality="OK", reasons=[],
            )
            deal_id = h.insert_deal(
                cur, offer_id=offer_id, rule="DEEP_DISCOUNT_CLAIMED", lane="CLAIMED",
                status="CONFIRMING", detected_observation_id=observation_id,
                detected_via="DISCOVERY_GRID", price_cents=100, reference_kind="RETAILER_CLAIMED",
                reference_cents=1000, discount_pct=pct,
            )
            cur.execute("SELECT discount_tier FROM deals WHERE id = %s", (deal_id,))
            assert cur.fetchone()[0] == expected, pct

        # The tier moves with the price and cannot be written by hand.
        cur.execute("UPDATE deals SET discount_pct = %s WHERE id = %s RETURNING discount_tier", (main, deal_id))
        assert cur.fetchone()[0] == "MAIN"
        with pytest.raises(psycopg.errors.GeneratedAlways):
            cur.execute("UPDATE deals SET discount_tier = 'SECOND' WHERE id = %s", (deal_id,))


def _retailer_of(cur, offer_id: int) -> int:
    cur.execute(
        "SELECT l.retailer_id FROM offers o JOIN listings l ON l.id = o.listing_id WHERE o.id = %s",
        (offer_id,),
    )
    return cur.fetchone()[0]


def test_rerun_rollback_and_reapply(fresh_db):  # noqa: F811
    with fresh_db.cursor() as cur:
        cur.execute(_UP)  # running it again changes nothing and does not fail
        cur.execute(_DOWN_024)  # 021 is rolled back after every later migration

        # A backfilled product is put back by the rollback.
        product_id, _ = _product(cur, "other", "s021-backfilled")
        cur.execute(
            "UPDATE products SET original_category = category, original_name = name, "
            "category = 'kayak', name = 'Renamed' WHERE id = %s",
            (product_id,),
        )
        # One created with a new category stops it, leaving everything in place.
        later_id, _ = _product(cur, "net", "s021-later")
        with pytest.raises(psycopg.errors.RaiseException, match="1 product"):
            cur.execute(_DOWN)
        cur.execute("SELECT category FROM products WHERE id = %s", (product_id,))
        assert cur.fetchone()[0] == "kayak"

        cur.execute("UPDATE products SET category = 'other' WHERE id = %s", (later_id,))
        cur.execute(_DOWN)
        cur.execute(_DOWN)  # safe to repeat
        cur.execute("SELECT category, name FROM products WHERE id = %s", (product_id,))
        assert cur.fetchone() == ("other", "s021-backfilled")
        cur.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
            "AND column_name IN ('is_hidden', 'image_url', 'discount_tier', 'original_name') "
            "AND table_name IN ('products', 'listings', 'deals')"
        )
        assert cur.fetchone()[0] == 0
        with pytest.raises(psycopg.errors.CheckViolation):
            _product(cur, "kayak", "s021-old-check")

        cur.execute(_UP)
        _product(cur, "kayak", "s021-reapplied")
