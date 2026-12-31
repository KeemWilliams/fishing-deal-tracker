"""Persists what one fetched store page yielded: enrollment, grid-row ingest
and parsed listings. The caller owns the transaction around it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from fpt.core.models import PageType
from fpt.pipeline.validate import ObservationContext, ObservationInput, validate_observation
from fpt.scheduler import enroller, listing_ingest
from fpt.scheduler.variant_ingest import ingest_variant_listings
from fpt.store.observations import get_or_create_crawl_task
from fpt.store.pipeline import ingest_parsed_listing


@dataclass
class PagePersisted:
    persisted_count: int = 0
    observations: list[dict] = field(default_factory=list)
    deal_actions: list[dict] = field(default_factory=list)


def persist_store_page(
    conn,
    *,
    retailer_cfg: dict,
    retailer_id: int | None,
    page_cfg: dict,
    url: str,
    page_type: PageType,
    category: str,
    parse_result,
    response,
    adapter,
    allowed_hosts,
    resolver,
    page_result: dict,
    should_stop: Callable[[], bool] = lambda: False,
) -> PagePersisted:
    """`conn` None (or a retailer not in the DB) validates listings only.
    Adds `listing_ingest` / `enrolled` counts to `page_result`."""
    slug = retailer_cfg["slug"]
    out = PagePersisted()
    persisting = conn is not None and retailer_id is not None
    reads_variants = getattr(adapter, "reads_variants", False)
    disc_crawl_task_id = None

    # A grid's rows arrive as `parse_result.discovered`, a product or API page's
    # offers as `parse_result.listings` (architecture doc 3.1).
    if persisting and parse_result.discovered:
        enroll_cur = conn.cursor()
        discovery_page_id = enroller.get_or_create_discovery_page(
            enroll_cur, retailer_id=retailer_id, page_type=page_type, url=page_cfg["url"],
            category_hint=category, interval_minutes=page_cfg.get("interval_minutes", 1440),
            max_pages=page_cfg.get("max_pages", 1), seen_at=response.fetched_at,
            item_count=len(parse_result.discovered),
        )
        disc_crawl_task_id = get_or_create_crawl_task(
            enroll_cur, retailer_id=retailer_id, kind="DISCOVERY", page_type=page_type,
            url=url, dedupe_key=f"DISCOVERY:{slug}:{url}:{response.snapshot_ref}",
        )

        # Grid rows that already carry price and was-price are ingested
        # directly (fpt/scheduler/listing_ingest.py) and not enrolled for a
        # product fetch. `listing_complete: false` turns this off per store.
        listing_ingest_eligible_urls: frozenset[str] = frozenset()
        if not reads_variants and retailer_cfg.get("listing_complete", True):
            listing_outcome = listing_ingest.ingest_discovered_items_as_observations(
                conn, retailer_id=retailer_id, retailer_slug=slug, category=category,
                page_type=page_type, discovered=parse_result.discovered, response=response,
                adapter_version=adapter.adapter_version, crawl_task_id=disc_crawl_task_id,
            )
            page_result["listing_ingest"] = {
                "eligible": listing_outcome.eligible_count,
                "ineligible": listing_outcome.ineligible_count,
            }
            listing_ingest_eligible_urls = frozenset(
                item.product_url for item in parse_result.discovered
                if listing_ingest.is_eligible_for_listing_ingest(item)
            )
            for lo in listing_outcome.outcomes:
                out.persisted_count += len(lo.observations)
                for action in lo.deal_actions:
                    if action.kind != "none":
                        out.deal_actions.append(
                            {
                                "retailer": slug,
                                "kind": action.kind,
                                "deal_id": action.deal_id,
                                "confirm_status": action.confirm_status,
                                "source": "listing_ingest",
                            }
                        )
        if reads_variants:
            # Read per variant below, so there is nothing to enroll them for.
            listing_ingest_eligible_urls = frozenset(listing.url for listing in parse_result.listings)

        enroll_outcome = enroller.enroll_discovery_page(
            enroll_cur, retailer_id=retailer_id, discovery_page_id=discovery_page_id,
            page_type=page_type, category_hint=category, crawl_task_id=disc_crawl_task_id,
            discovered=parse_result.discovered, seen_at=response.fetched_at,
            tracked_url_cap=retailer_cfg.get("tracked_url_cap"),
            allowed_hosts=allowed_hosts, resolver=resolver,
            skip_enroll_urls=listing_ingest_eligible_urls,
        )
        page_result["enrolled"] = {
            "hits": len(enroll_outcome.discovery_hit_ids),
            "tasks_enqueued": enroll_outcome.tasks_enqueued,
            "items_capped": enroll_outcome.items_capped,
            "items_unsafe": enroll_outcome.items_unsafe,
            "items_skipped": enroll_outcome.items_skipped,
        }

    if persisting and reads_variants and disc_crawl_task_id is not None:
        variants = ingest_variant_listings(
            conn, retailer_id=retailer_id, retailer_slug=slug, category=category,
            listings=parse_result.listings, response=response,
            adapter_version=adapter.adapter_version, crawl_task_id=disc_crawl_task_id,
            should_stop=should_stop,
        )
        page_result["variants"] = {
            "stored": len(variants.outcomes),
            "skipped_unbuyable": variants.skipped_unbuyable,
            "superseded_offers": variants.superseded_offers,
        }
        if variants.stopped_early:
            page_result["stopped_early"] = True
        ingested = variants.outcomes
    else:
        ingested = (
            (listing, ingest_parsed_listing(
                conn, retailer_id=retailer_id, retailer_slug=slug, category=category,
                listing=listing, response=response, adapter_version=adapter.adapter_version,
            ) if persisting else None)
            for listing in parse_result.listings
        )

    for listing, outcome in ingested:
        if outcome is not None:
            out.persisted_count += len(outcome.observations)
            for offer, recorded in zip(listing.offers, outcome.observations):
                out.observations.append(
                    {
                        "retailer": slug,
                        "retailer_sku": listing.retailer_sku,
                        "price_cents": offer.price_cents,
                        "condition": offer.condition.value,
                        "quality": recorded.quality,
                        "reasons": recorded.reasons,
                        "was_duplicate": recorded.was_duplicate,
                    }
                )
            for action in outcome.deal_actions:
                if action.kind != "none":
                    out.deal_actions.append(
                        {
                            "retailer": slug,
                            "retailer_sku": listing.retailer_sku,
                            "kind": action.kind,
                            "deal_id": action.deal_id,
                            "confirm_status": action.confirm_status,
                        }
                    )
        else:
            # Dry run: validate only.
            for offer in listing.offers:
                obs_input = ObservationInput(
                    price_cents=offer.price_cents,
                    currency="USD",
                    category=category,
                    claimed_reference_cents=offer.claimed_reference_cents,
                    on_clearance=offer.on_clearance,
                    unit_count=offer.unit_count,
                    variant_key_observed=None,
                    availability=offer.availability,
                    condition_wording_mapped=offer.condition is not None,
                    is_used_page_type=page_type == PageType.USED_LISTING,
                )
                result = validate_observation(obs_input, ObservationContext())
                out.observations.append(
                    {
                        "retailer": slug,
                        "retailer_sku": listing.retailer_sku,
                        "price_cents": offer.price_cents,
                        "condition": offer.condition.value,
                        "quality": result.quality,
                        "reasons": result.reasons,
                    }
                )
    return out
