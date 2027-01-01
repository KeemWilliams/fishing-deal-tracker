"""A store switched off in config never supplies a reference price."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from fpt.export import runner
from fpt.export.storage import LocalStorage
from fpt.store import deals as deals_store
from fpt.store.batch_deal_book import BatchDealBook

from ._fresh_db import fresh_db, template_db  # noqa: F401
from ._harness import insert_deal, insert_observation
from .test_export_history import DISABLED, Catalog

DISABLED_HOST = "https://www.tacklewarehouse.com"


class Market:
    """One variant seen at an enabled store, a second enabled store and a
    disabled one."""

    def __init__(self, conn, slug: str = "rod-a"):
        self.conn = conn
        self.cur = conn.cursor()
        self.here = Catalog(conn)
        self.other = Catalog(conn, "penn", "https://www.pennfishing.com")
        self.off = Catalog(conn, DISABLED, DISABLED_HOST)
        self.variant = self.here.variant(slug)
        self.slug = slug

    def sell(self, store: Catalog, price: int, condition: str = "NEW", *,
             shipping: int | None = None) -> tuple[int, int]:
        offer = store.offer(self.variant, f"{self.slug}-{store.host[8:20]}-{condition}", condition)
        self.cur.execute("UPDATE listings SET unit_count = 1 WHERE id = "
                         "(SELECT listing_id FROM offers WHERE id = %s)", (offer,))
        # Observations are append-only, so shipping is set on insert.
        return offer, insert_observation(
            self.cur, offer_id=offer, crawl_task_id=store.task, task_kind="CONFIRM",
            observed_at=datetime.now(timezone.utc) - timedelta(minutes=1), price_cents=price,
            on_clearance=False, availability="IN_STOCK", quality="OK", reasons=[],
            shipping_cents=shipping,
        )

    def deal(self, offer: int, observation: int, *, kind: str, reference: int, lane: str = "VERIFIED",
             detail: dict | None = None, claimed: int | None = None, price: int = 4000) -> None:
        rules = {"VERIFIED": "DEEP_DISCOUNT_NEW", "CLAIMED": "DEEP_DISCOUNT_CLAIMED",
                 "USED": "USED_VS_CURRENT_NEW"}
        insert_deal(
            self.cur, offer_id=offer, rule=rules[lane], lane=lane, status="ACTIVE",
            detected_observation_id=observation, confirming_observation_id=observation,
            detected_via="PRODUCT_PAGE", price_cents=price, reference_kind=kind,
            reference_cents=reference, reference_detail=detail or {}, discount_pct=60.0,
            claimed_reference_cents=claimed, claimed_reference_kind="WAS" if claimed else None,
        )


def cross(market: Market, offer_id: int):
    """(single path, batch path) for one offer's cross-retailer reference."""
    context = deals_store.get_offer_context(market.cur, offer_id)
    single = deals_store.resolve_cross_retailer(
        market.cur, offer_id=offer_id, variant_id=context["variant_id"],
        condition_group=context["condition_group"], unit_count=context["unit_count"],
        category=context["category"],
    )
    book = BatchDealBook(market.cur)
    book.load([offer_id], {})
    batch = book.verified_reference(offer_id)
    return (single.price_cents if single else None), (batch.cents if batch else None)


def test_cross_retailer_lookup_ignores_a_disabled_store(fresh_db):  # noqa: F811
    market = Market(fresh_db)
    offer, _ = market.sell(market.here, 4000)
    market.sell(market.off, 9000)
    assert cross(market, offer) == (None, None)
    market.sell(market.other, 11000)
    assert cross(market, offer) == (11000, 11000)  # not the cheaper disabled 9000


def test_current_new_lookups_ignore_a_disabled_store(fresh_db):  # noqa: F811
    market = Market(fresh_db)
    used, _ = market.sell(market.here, 4000, "USED_GOOD")
    market.sell(market.off, 9000)

    def lookups():
        plain = deals_store.resolve_current_new_for_variant(
            market.cur, variant_id=market.variant, exclude_offer_id=used)
        full = deals_store.resolve_current_new_reference_with_identity(
            market.cur, variant_id=market.variant, exclude_offer_id=used)
        return plain, full.cents if full else None

    assert lookups() == (None, None)
    market.sell(market.other, 11000)
    assert lookups() == (11000, 11000)


def published(conn) -> set[str]:
    _, feed, _ = runner.build_export_documents(conn, generated_at=datetime.now(timezone.utc))
    return {d["product_slug"] for d in feed["deals"]}


def test_a_deal_recorded_against_a_disabled_store_is_not_published(fresh_db):  # noqa: F811
    for slug, source in (("from-off", DISABLED), ("from-penn", "penn"), ("from-nobody", None)):
        market = Market(fresh_db, slug)
        offer, observation = market.sell(market.here, 4000)
        market.deal(offer, observation, kind="CROSS_RETAILER_NEW", reference=10000,
                    detail={"retailer": source} if source else {})
    assert published(fresh_db) == {"from-penn"}


def test_a_used_deal_priced_against_a_disabled_store_is_not_published(fresh_db):  # noqa: F811
    for slug, new_at_off, new_at_penn, reference in (
        ("from-off", 9000, 11000, 9000),
        ("from-penn", 9000, 11000, 11000),
        ("both-agree", 9000, 9000, 9000),
    ):
        market = Market(fresh_db, slug)
        market.sell(market.off, new_at_off)
        market.sell(market.other, new_at_penn)
        offer, observation = market.sell(market.here, 4000, "USED_GOOD", shipping=0)
        market.deal(offer, observation, kind="CURRENT_NEW", reference=reference, lane="USED")
    assert published(fresh_db) == {"from-penn", "both-agree"}


def test_a_reference_later_replaced_by_a_disabled_price_is_not_published(fresh_db):  # noqa: F811
    """A recheck changes reference_cents but not the recorded source."""
    for slug, kind, lane, detail, claimed, reference in (
        ("claim-replaced", "RETAILER_CLAIMED", "CLAIMED", {}, 8000, 9000),
        ("claim-kept", "RETAILER_CLAIMED", "CLAIMED", {}, 9000, 9000),
        ("history-replaced", "OWN_HISTORY_MEDIAN_90D", "VERIFIED", {"days": 30}, None, 9000),
        ("history-own", "OWN_HISTORY_MEDIAN_90D", "VERIFIED", {"days": 30}, None, 4000),
    ):
        market = Market(fresh_db, slug)
        market.sell(market.off, 9000 if slug != "history-own" else 4000)
        offer, observation = market.sell(market.here, 4000)
        market.deal(offer, observation, kind=kind, reference=reference, lane=lane,
                    detail=detail, claimed=claimed, price=3000)
    assert published(fresh_db) == {"claim-kept", "history-own"}


def test_the_dropped_deals_do_not_trip_the_missing_deals_gate(fresh_db, tmp_path):  # noqa: F811
    for i in range(4):
        market = Market(fresh_db, f"off-{i}")
        offer, observation = market.sell(market.here, 4000)
        market.deal(offer, observation, kind="CROSS_RETAILER_NEW", reference=10000,
                    detail={"retailer": DISABLED})
    market = Market(fresh_db, "good")
    offer, observation = market.sell(market.here, 4000)
    market.deal(offer, observation, kind="RETAILER_CLAIMED", reference=10000, lane="CLAIMED",
                claimed=10000)

    outcome = runner.run_export(fresh_db, LocalStorage(tmp_path))

    assert outcome.promoted, outcome.gate_failures
    feed = json.loads((tmp_path / "latest" / "deals.json").read_text())
    assert [d["product_slug"] for d in feed["deals"]] == ["good"]
