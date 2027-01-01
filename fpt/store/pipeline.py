"""Single entrypoint wiring parse -> validate -> store -> detect -> confirm
for one `ParsedListing` (one retailer SKU) observed on one fetch.

This is what fpt/cli.py's tick path calls per listing/offer instead of the
old `_try_db_persist`, which never wrote a row (HANDOFF CRITICAL-1).

Scope boundary, deliberately: this module ingests `ParsedListing`s -- i.e.
PRODUCT-page (or API_BATCH) results that already carry real offers. A
`CLEARANCE_LISTING`/`USED_LISTING` grid's `DiscoveredItem`s are NEVER
routed through here (architecture doc 3.1: "A grid row from a listing page
is never an observation"); enrolling a `DiscoveredItem` into a tracked
product-page fetch is scheduler/enroller territory (architecture 2.2,
explicitly out of fpt/cli.py's stated scope) and is not built here --
flagged as a HIGH uncertainty in the HANDOFF, since it means today's
`config/discovery_pages.yaml` (CLEARANCE_LISTING/USED_LISTING only) cannot
by itself produce a persisted observation end to end without a caller that
also fetches the product page for a discovered item.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from fpt.adapters._shared import load_allowed_hosts, sanitize_offer_url
from fpt.adapters.base import FetchResponse, PageType, ParsedListing, ParsedOffer
from fpt.core.gtin import normalize_all
from fpt.core.normalize.brands import canonical_brand
from fpt.core.normalize.keys import build_variant_key
from fpt.core.normalize.rods import normalize_rod_attributes
from fpt.pipeline.validate import (
    ObservationContext,
    ObservationInput,
    ValidationResult,
    validate_observation,
)
from fpt.store import catalog, listings as listings_store
from fpt.store.categorize import apply_categories, category_for, fill_brands, stored_variants
from fpt.store.deal_book import SqlDealBook
from fpt.store.deal_flow import DealAction, Sighting, apply_sighting
from fpt.store.observations import (
    RecordedObservation,
    default_task_kind,
    get_or_create_crawl_task,
    record_observation,
)

logger = logging.getLogger(__name__)

def _normalize_attributes(category: str, attributes_raw: dict) -> dict:
    if category == "rod":
        # TW's style-item map is exactly what normalize_rod_attributes
        # expects; other adapters' attributes_raw shapes are not rod-style
        # maps, so this only fires for the one category with a real
        # normalizer implemented today (fpt/core/normalize/rods.py).
        return normalize_rod_attributes(attributes_raw)
    return dict(attributes_raw)


def _fallback_variant_key(retailer_slug: str, retailer_sku: str) -> str:
    """When required category attributes are missing (or no normalizer
    exists yet for that category -- only `rod` has one), the offer must
    still be tracked (architecture 4.2: "the offer is still tracked").
    This key is retailer-scoped and therefore never accidentally collides
    with, or auto-matches against, another retailer's listing -- it is a
    storage placeholder, not a claim of identity."""
    return f"raw:{retailer_slug}:{retailer_sku}"


@dataclass(frozen=True)
class PreparedListing:
    """What is derived from a parsed listing before anything is stored."""

    attributes_norm: dict
    gtin14: list
    variant_key: str
    brand_display: str | None
    model_key: str


def prepare_listing(
    retailer_slug: str, category: str, listing: ParsedListing, brand_aliases: dict | None = None
) -> PreparedListing:
    attributes_norm = _normalize_attributes(category, dict(listing.attributes_raw))
    variant_key = build_variant_key(category, attributes_norm)
    if variant_key is None:
        variant_key = _fallback_variant_key(retailer_slug, listing.retailer_sku)
    # model_key groups variants under one product (e.g. every size/power of
    # "Triumph Spinning Rod"); it is coarser than variant_key on purpose.
    # No title/model parser exists yet (out of this task's scope -- see
    # HANDOFF), so this falls back to the retailer's own model_raw/title,
    # meaning products rarely merge across retailers without a shared
    # model_raw string. GTIN matching (catalog.resolve_or_create_variant)
    # still links the *variant* across retailers regardless of this.
    return PreparedListing(
        attributes_norm=attributes_norm,
        gtin14=normalize_all(list(listing.gtin_raw)),
        variant_key=variant_key,
        brand_display=canonical_brand(listing.brand_raw, aliases=brand_aliases) or listing.brand_raw,
        model_key=catalog.slugify(listing.model_raw or listing.title_raw or listing.retailer_sku),
    )


def validate_offer(
    offer: ParsedOffer,
    *,
    listing: ParsedListing,
    category: str,
    variant_key: str,
    page_type: PageType,
    last_ok: tuple[int | None, int | None],
    category_bands: dict,
    thresholds: dict | None = None,
) -> ValidationResult:
    obs_input = ObservationInput(
        price_cents=offer.price_cents,
        currency="USD",
        category=category,
        claimed_reference_cents=offer.claimed_reference_cents,
        on_clearance=offer.on_clearance,
        unit_count=offer.unit_count,
        variant_key_observed=variant_key,
        availability=offer.availability,
        condition_wording_mapped=True,
        is_used_page_type=page_type == PageType.USED_LISTING,
    )
    return validate_observation(
        obs_input,
        ObservationContext(
            last_ok_price_cents=last_ok[0],
            last_ok_unit_count=last_ok[1],
            listing_variant_key_observed=variant_key,
            listing_unit_count=listing.offers[0].unit_count if listing.offers else None,
        ),
        category_bands=category_bands,
        thresholds=thresholds,
    )


@dataclass(frozen=True)
class IngestOutcome:
    # `listing_id` is None only when the listing was rejected outright
    # (H1: no persistable URL) -- see `rejected_reason`. Every other field
    # stays at its empty default in that case, so a caller that only reads
    # `outcome.observations` / `outcome.deal_actions` (as fpt/cli.py does)
    # sees an empty, harmless result rather than needing a special case.
    listing_id: int | None
    offer_ids: list[int] = field(default_factory=list)
    observations: list[RecordedObservation] = field(default_factory=list)
    deal_actions: list[DealAction] = field(default_factory=list)
    rejected_reason: str | None = None


def _resolve_persisted_url(*, retailer_slug: str, candidate_url: str | None, requested_url: str | None) -> str | None:
    """H1: the URL persisted for a listing must be https on a host this
    retailer actually serves. Tries the page-content URL first, then falls
    back to the URL we ourselves requested (never `response.final_url` --
    see `sanitize_offer_url`'s docstring for why). Returns None when
    neither passes, meaning the caller must reject the listing outright
    rather than store an unsafe URL."""
    allowed_hosts = load_allowed_hosts(retailer_slug)
    return sanitize_offer_url(candidate_url, allowed_hosts=allowed_hosts, fallback_url=requested_url)


def _last_ok_context(cur, offer_id: int) -> tuple[int | None, int | None]:
    cur.execute(
        "SELECT price_cents, unit_count FROM price_observations "
        "WHERE offer_id = %s AND quality = 'OK' ORDER BY observed_at DESC LIMIT 1",
        (offer_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None, None
    return row[0], row[1]


def _category_floor_cents(category: str, category_bands: dict) -> int | None:
    band = category_bands.get(category, {})
    return band.get("floor_cents")


def ingest_parsed_listing(
    conn,
    *,
    retailer_id: int,
    retailer_slug: str,
    category: str,
    listing: ParsedListing,
    response: FetchResponse,
    adapter_version: str,
    task_kind: str | None = None,
    category_bands: dict | None = None,
    crawl_task_id: int | None = None,
    skip_confirm_task_enqueue: bool = False,
) -> IngestOutcome:
    """Persists one PRODUCT-page (or API_BATCH) `ParsedListing` and all of
    its offers, then runs deal detection/confirmation for each offer.

    Never called for a response whose block/outcome check was not OK, and
    never called with a `ParsedListing` built from a listing/grid page --
    both are the caller's responsibility (see module docstring).

    `crawl_task_id`: pass the id of a `crawl_tasks` row the CALLER already
    leased/created for this fetch (fpt/scheduler/queue.py's ENROLL/CONFIRM
    drain loop always has one) so this function attributes observations to
    THAT row instead of creating a second one. Before this parameter
    existed, this function always called `get_or_create_crawl_task` with
    its own dedupe key (`{kind}:{retailer_slug}:{retailer_sku}:
    {snapshot_ref}`) -- a different key than the queue's own
    (`{kind}:{retailer_id}:{url}` / `{kind}:{deal_id}`) -- so every real
    ENROLL/CONFIRM fetch produced TWO crawl_tasks rows: the one the queue
    leased (left with zero observations attributed) and this function's
    own duplicate (the one price_observations actually references). Leave
    unset only for callers with no crawl_tasks row of their own yet (e.g.
    ad hoc/test callers, or a future BASELINE path with no queue lease).

    `skip_confirm_task_enqueue` (mission item 3/4, 2026-09-13): when a
    freshly detected CANDIDATE would normally get a queued CONFIRM
    crawl_task (a per-product PRODUCT-page fetch, `fpt.store.deals.
    enqueue_confirm_task`), pass True to suppress that enqueue. Set this
    when the CALLER already guarantees its own re-observation path will
    supply the confirming fetch instead -- today, only
    `fpt.scheduler.listing_ingest` does this (a second discovery-listing
    sweep re-ingests the same synthetic offer and confirms it directly,
    per that module's docstring). Leaving this False (the default) is
    correct for every other caller: a real PRODUCT-page ENROLL fetch has
    no other path back to this offer, so it must queue a CONFIRM task."""
    from fpt.pipeline.validate import load_category_bands

    # H1: reject the whole listing before any DB write if we cannot land on
    # a safe (https, allowed-host) URL to persist. The adapters already
    # sanitize at parse time (fpt/adapters/academy.py, jandh.py), but this
    # is the single authoritative gate that applies to every retailer's
    # adapter, including ones that don't sanitize their own output.
    persisted_url = _resolve_persisted_url(
        retailer_slug=retailer_slug, candidate_url=listing.url, requested_url=response.request.url
    )
    if persisted_url is None:
        logger.warning(
            "pipeline.ingest_rejected retailer=%s sku=%s reason=unsafe_listing_url candidate_url=%s",
            retailer_slug, listing.retailer_sku, listing.url,
        )
        return IngestOutcome(listing_id=None, rejected_reason="unsafe_listing_url")

    bands = category_bands if category_bands is not None else load_category_bands()
    page_type = response.request.page_type
    kind = task_kind or default_task_kind(page_type)

    cur = conn.cursor()

    prepared = prepare_listing(retailer_slug, category, listing)
    attributes_norm, gtin14 = prepared.attributes_norm, prepared.gtin14
    variant_key, brand_display = prepared.variant_key, prepared.brand_display
    model_key = prepared.model_key

    # `category` is the page's hint: it still picks the variant key above, so
    # identity does not move when the classification does.
    classified = category_for(listing, category)
    held = stored_variants(cur, retailer_id, [listing.retailer_sku]).get(listing.retailer_sku)
    if held:  # already stored: keep its product and variant, create nothing
        variant_id, match_status = held
        catalog.merge_gtins_into_variant(cur, variant_id, gtin14)
    else:
        _, variant_id, match_status = catalog.resolve_or_create_variant(
            cur,
            brand_raw=brand_display,
            category=classified,
            model_key=model_key,
            variant_key=variant_key,
            label=listing.variant_label_raw or listing.title_raw,
            product_name=listing.product_name or listing.title_raw,
            attributes=attributes_norm,
            unit_count=listing.offers[0].unit_count if listing.offers else None,
            gtin14=gtin14,
        )
    fill_brands(cur, [(variant_id, brand_display)])
    stored_category = apply_categories(cur, [(variant_id, classified)])[variant_id]
    floor_cents = _category_floor_cents(stored_category, bands)

    listing_id = listings_store.upsert_listing(
        cur,
        retailer_id=retailer_id,
        retailer_sku=listing.retailer_sku,
        retailer_product_code=listing.retailer_product_code,
        url=persisted_url,
        title_raw=listing.title_raw,
        brand_raw=brand_display,
        model_raw=listing.model_raw,
        variant_label_raw=listing.variant_label_raw,
        attributes_raw={**listing.attributes_raw, **listing.meta_raw},
        attributes_norm=attributes_norm,
        variant_key_observed=variant_key,
        gtin14=gtin14,
        mpn_raw=listing.mpn_raw,
        unit_count=listing.offers[0].unit_count if listing.offers else None,
        variant_id=variant_id,
        match_status=match_status,
    )

    if crawl_task_id is None:
        # No pre-leased task from the caller -- fall back to creating/
        # reusing our own, keyed so a replayed identical fetch (same
        # snapshot_ref) still dedupes against itself.
        dedupe_key = f"{kind}:{retailer_slug}:{listing.retailer_sku}:{response.snapshot_ref}"
        crawl_task_id = get_or_create_crawl_task(
            cur, retailer_id=retailer_id, kind=kind, page_type=page_type,
            url=persisted_url, dedupe_key=dedupe_key,
        )

    outcome = IngestOutcome(listing_id=listing_id)

    for offer in listing.offers:
        seller_id = listings_store.get_or_create_seller(
            cur, retailer_id=retailer_id, seller_key=offer.seller_key,
            seller_type=offer.seller_type, name=offer.seller_name,
        )
        offer_id = listings_store.upsert_offer(
            cur, listing_id=listing_id, seller_id=seller_id, offer_key=offer.offer_key,
            condition=offer.condition, condition_raw=offer.condition_raw,
        )
        outcome.offer_ids.append(offer_id)

        validation = validate_offer(
            offer, listing=listing, category=stored_category, variant_key=variant_key,
            page_type=page_type,
            last_ok=_last_ok_context(cur, offer_id), category_bands=bands,
        )

        recorded = record_observation(
            cur, offer_id=offer_id, crawl_task_id=crawl_task_id, task_kind=kind,
            observed_at=response.fetched_at, price_cents=offer.price_cents,
            shipping_cents=offer.shipping_cents, claimed_reference_cents=offer.claimed_reference_cents,
            claimed_reference_kind=offer.claimed_reference_kind.value if offer.claimed_reference_kind else None,
            on_clearance=offer.on_clearance, availability=offer.availability.value,
            stock_qty=offer.stock_qty, stock_qty_is_floor=offer.stock_qty_is_floor,
            restock_date=offer.restock_date, unit_count=offer.unit_count,
            variant_key_observed=variant_key, validation=validation,
            adapter_version=adapter_version, snapshot_ref=response.snapshot_ref,
        )
        outcome.observations.append(recorded)
        logger.info(
            "pipeline.observation_recorded retailer=%s sku=%s offer_id=%s price_cents=%s quality=%s "
            "reasons=%s was_duplicate=%s",
            retailer_slug, listing.retailer_sku, offer_id, offer.price_cents, validation.quality,
            validation.reasons, recorded.was_duplicate,
        )

        if recorded.was_duplicate:
            continue  # idempotent re-run: never re-detect/re-confirm off a replayed fetch

        if validation.quality != "OK":
            logger.info(
                "pipeline.observation_not_ok retailer=%s sku=%s offer_id=%s quality=%s reasons=%s",
                retailer_slug, listing.retailer_sku, offer_id, validation.quality, validation.reasons,
            )
        sighting = Sighting(
            offer_id=offer_id, offer=offer, listing=listing, variant_key=variant_key,
            observed_id=recorded.observation_id, observed_at=response.fetched_at, page_type=page_type,
            quality=validation.quality, reasons=validation.reasons, category=stored_category,
            category_floor_cents=floor_cents, hint_category=category,
        )
        actions = apply_sighting(
            SqlDealBook(cur), sighting, retailer_id=retailer_id, listing_url=persisted_url,
            skip_confirm_task_enqueue=skip_confirm_task_enqueue,
        )
        for action in actions:
            if action.kind != "none":
                logger.info(
                    "pipeline.deal_action retailer=%s sku=%s offer_id=%s deal_id=%s kind=%s status=%s",
                    retailer_slug, listing.retailer_sku, offer_id, action.deal_id, action.kind,
                    action.confirm_status,
                )
        outcome.deal_actions.extend(actions)

    return outcome
