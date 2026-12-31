"""Stores the variants read straight from a Shopify collection page.

The whole page costs a fixed number of database statements: it is planned in
memory, its rows are written in bulk, and the deal rules run against a
prefetched book. The caller owns the transaction.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from itertools import groupby
from typing import Callable

from fpt.adapters._shared import load_allowed_hosts, sanitize_offer_url
from fpt.core.models import Availability, FetchResponse, ParsedListing
from fpt.core.normalize.brands import load_brand_aliases
from fpt.pipeline.validate import load_category_bands, load_guard_thresholds
from fpt.store import variant_batch
from fpt.store.batch_deal_book import BatchDealBook
from fpt.store.deal_flow import Sighting, apply_sighting
from fpt.store.observations import RecordedObservation, default_task_kind
from fpt.store.pipeline import IngestOutcome, prepare_listing, validate_offer
from fpt.store.shopify_identity import (
    ShopifyListingIndex,
    adopt_existing_offer,
    stored_offer_keys,
    superseded_offer_ids,
)

logger = logging.getLogger(__name__)

_BUYABLE = (Availability.IN_STOCK, Availability.STORE_ONLY)


def _discount(listing: ParsedListing) -> float:
    offer = listing.offers[0]
    was, price = offer.claimed_reference_cents, offer.price_cents
    if offer.availability not in _BUYABLE or not was or price is None:
        return 0.0
    return max(0.0, (was - price) / was)


def products_by_discount(listings) -> list[list[ParsedListing]]:
    """Variants grouped by product page, biggest discount first. A run can end
    inside a page and the next starts over, so likely deals go first."""
    groups = [list(group) for _, group in groupby(listings, key=lambda item: item.url)]
    return sorted(groups, key=lambda group: max(map(_discount, group)), reverse=True)


@dataclass
class VariantIngestResult:
    outcomes: list[tuple[ParsedListing, IngestOutcome]] = field(default_factory=list)
    skipped_unbuyable: int = 0
    superseded_offers: int = 0
    stopped_early: bool = False


def _plan(
    cur, result: VariantIngestResult, *, retailer_id: int, retailer_slug: str, listings,
    response: FetchResponse, should_stop: Callable[[], bool],
) -> tuple[list[variant_batch.Variant], list[str]]:
    """Which listings to store, under which row, and which product pages were
    reached."""
    index = ShopifyListingIndex(cur, retailer_id)
    allowed_hosts = load_allowed_hosts(retailer_slug)
    variants: list[variant_batch.Variant] = []
    urls: list[str] = []
    for group in products_by_discount(listings):
        if should_stop():
            result.stopped_early = True
            break
        urls.append(group[0].url)
        for listing in group:
            row = index.find(listing)
            # A sold-out variant never seen before has nothing to publish or close.
            if row is None and listing.offers[0].availability not in _BUYABLE:
                result.skipped_unbuyable += 1
                continue
            listing = replace(listing, retailer_sku=index.sku_for(listing))
            persisted_url = sanitize_offer_url(
                listing.url, allowed_hosts=allowed_hosts, fallback_url=response.request.url
            )
            if persisted_url is None:
                logger.warning(
                    "pipeline.ingest_rejected retailer=%s sku=%s reason=unsafe_listing_url candidate_url=%s",
                    retailer_slug, listing.retailer_sku, listing.url,
                )
                result.outcomes.append(
                    (listing, IngestOutcome(listing_id=None, rejected_reason="unsafe_listing_url"))
                )
                continue
            listing_id = row.listing_id if row else None
            variants.append(variant_batch.Variant(listing, listing_id, persisted_url))
            index.remember(
                listing_id, listing.retailer_sku, listing.url, listing.meta_raw["_shopify_variant_id"]
            )
    return variants, urls


def _record(
    cur, variants, offer_ids: list[int], *, response: FetchResponse,
    adapter_version: str, crawl_task_id: int,
) -> list[tuple]:
    """Validates and stores one observation per offer. Returns, per variant,
    (offer_id, RecordedObservation)."""
    page_type = response.request.page_type
    bands, thresholds = load_category_bands(), load_guard_thresholds()
    last_ok = variant_batch.last_ok_observations(cur, offer_ids)
    replayed = variant_batch.observations_of_fetch(cur, offer_ids, response.snapshot_ref)

    checks, rows = [], {}
    for v, offer_id in zip(variants, offer_ids):
        offer = v.listing.offers[0]
        validation = validate_offer(
            offer, listing=v.listing, category=v.category, variant_key=v.prepared.variant_key,
            page_type=page_type, last_ok=last_ok.get(offer_id, (None, None)),
            category_bands=bands, thresholds=thresholds,
        )
        first = offer_id not in replayed and offer_id not in rows
        checks.append((offer_id, validation, not first))
        if first:
            rows[offer_id] = {
                "offer_id": offer_id, "crawl_task_id": crawl_task_id,
                "task_kind": default_task_kind(page_type), "observed_at": response.fetched_at,
                "price_cents": offer.price_cents, "shipping_cents": offer.shipping_cents,
                "claimed_reference_cents": offer.claimed_reference_cents,
                "claimed_reference_kind": (
                    offer.claimed_reference_kind.value if offer.claimed_reference_kind else None
                ),
                "on_clearance": offer.on_clearance, "availability": offer.availability.value,
                "stock_qty": offer.stock_qty, "stock_qty_is_floor": offer.stock_qty_is_floor,
                "restock_date": offer.restock_date, "unit_count": offer.unit_count,
                "variant_key_observed": v.prepared.variant_key, "quality": validation.quality,
                "quality_reasons": validation.reasons, "adapter_version": adapter_version,
                "snapshot_ref": response.snapshot_ref,
            }
    stored = {**replayed, **variant_batch.insert_observations(cur, list(rows.values()))}
    return [
        (offer_id, RecordedObservation(
            observation_id=stored[offer_id], quality=validation.quality,
            reasons=validation.reasons, was_duplicate=duplicate,
        ))
        for offer_id, validation, duplicate in checks
    ]


def ingest_variant_listings(
    conn,
    *,
    retailer_id: int,
    retailer_slug: str,
    category: str,
    listings,
    response: FetchResponse,
    adapter_version: str,
    crawl_task_id: int,
    should_stop: Callable[[], bool] = lambda: False,
) -> VariantIngestResult:
    """Stops between products when `should_stop` says so; products not reached
    are left exactly as they were."""
    result = VariantIngestResult()
    cur = conn.cursor()
    variants, urls = _plan(
        cur, result, retailer_id=retailer_id, retailer_slug=retailer_slug, listings=listings,
        response=response, should_stop=should_stop,
    )

    keys = stored_offer_keys(cur, [v.existing_listing_id for v in variants if v.existing_listing_id])
    aliases = load_brand_aliases()
    for v in variants:
        v.listing = adopt_existing_offer(v.listing, keys.get(v.existing_listing_id))
        v.prepared = prepare_listing(retailer_slug, category, v.listing, aliases)

    variant_batch.resolve_variants(cur, retailer_id, variants, category)
    variant_batch.upsert_listings(cur, retailer_id, variants)
    offer_ids = variant_batch.upsert_offers(cur, retailer_id, variants)
    superseded = superseded_offer_ids(
        cur, retailer_id=retailer_id, urls=urls, kept_listing_ids=[v.listing_id for v in variants]
    )
    recorded = _record(
        cur, variants, offer_ids, response=response,
        adapter_version=adapter_version, crawl_task_id=crawl_task_id,
    )

    book = BatchDealBook(cur)
    book.load(
        offer_ids + superseded,
        {
            observation.observation_id: {
                "variant_key_observed": v.prepared.variant_key,
                "unit_count": v.listing.offers[0].unit_count,
            }
            for v, (_, observation) in zip(variants, recorded)
        },
    )
    bands = load_category_bands()
    stored: list[tuple[ParsedListing, IngestOutcome]] = []
    for v, (offer_id, observation) in zip(variants, recorded):
        outcome = IngestOutcome(listing_id=v.listing_id, offer_ids=[offer_id],
                                observations=[observation])
        stored.append((v.listing, outcome))
        offer = v.listing.offers[0]
        logger.info(
            "pipeline.observation_recorded retailer=%s sku=%s offer_id=%s price_cents=%s quality=%s "
            "reasons=%s was_duplicate=%s",
            retailer_slug, v.listing.retailer_sku, offer_id, offer.price_cents, observation.quality,
            observation.reasons, observation.was_duplicate,
        )
        if observation.was_duplicate:
            continue  # a replayed fetch never re-detects or re-confirms
        sighting = Sighting(
            offer_id=offer_id, offer=offer, listing=v.listing, variant_key=v.prepared.variant_key,
            observed_id=observation.observation_id, observed_at=response.fetched_at,
            page_type=response.request.page_type, quality=observation.quality,
            reasons=observation.reasons, category=v.category,
            category_floor_cents=bands.get(v.category, {}).get("floor_cents"),
        )
        # The next sweep is the second sighting; no product fetch.
        outcome.deal_actions.extend(apply_sighting(
            book, sighting, retailer_id=retailer_id, listing_url=v.persisted_url,
            skip_confirm_task_enqueue=True,
        ))

    result.superseded_offers = len(superseded)
    for offer_id in superseded:
        book.close_open(offer_id, "superseded_by_variant")

    deal_ids = book.flush()
    for listing, outcome in stored:
        outcome.deal_actions[:] = [
            replace(action, deal_id=deal_ids.get(action.deal_id, action.deal_id))
            for action in outcome.deal_actions
        ]
        for action in outcome.deal_actions:
            if action.kind != "none":
                logger.info(
                    "pipeline.deal_action retailer=%s sku=%s offer_id=%s deal_id=%s kind=%s status=%s",
                    retailer_slug, listing.retailer_sku, outcome.offer_ids[0], action.deal_id,
                    action.kind, action.confirm_status,
                )
    result.outcomes.extend(stored)
    return result
