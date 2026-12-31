"""What one new observation does to an offer's deals: close them when it cannot
be bought, refresh a published deal, settle an unpublished one, or open a new
one. A deal up to `publish_on_first_sight_upper_pct` is published on the spot.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from fpt.adapters.base import PageType, ParsedListing, ParsedOffer
from fpt.core.models import Availability
from fpt.deals.confirm import confirm_candidate
from fpt.deals.detect import (
    DealCandidate,
    detect_deep_discount_claimed,
    detect_deep_discount_new,
    detect_used_vs_current_new,
)
from fpt.deals.references import claimed_inflated as compute_claimed_inflated
from fpt.store import deals as deals_store

_RULES = ("DEEP_DISCOUNT_NEW", "DEEP_DISCOUNT_CLAIMED", "USED_VS_CURRENT_NEW")
_BUYABLE = (Availability.IN_STOCK, Availability.STORE_ONLY)


@dataclass(frozen=True)
class DealAction:
    # "none" | "candidate_created" | "confirmed" | "refreshed" | "expired" | "closed"
    kind: str
    deal_id: int | None = None
    confirm_status: str | None = None


@dataclass(frozen=True)
class Sighting:
    """One stored observation of one offer."""

    offer_id: int
    offer: ParsedOffer
    listing: ParsedListing
    variant_key: str
    observed_id: int
    observed_at: datetime
    page_type: PageType
    quality: str
    reasons: list[str]
    category: str
    category_floor_cents: int | None
    # The crawl page's hint, for a queued confirm fetch; `category` is the product's.
    hint_category: str | None = None


def landed_price_cents(offer: ParsedOffer) -> tuple[int | None, int | None]:
    """(compare_price_cents, landed_price_cents_for_storage). The stored
    value is None when shipping is unknown, per architecture 3.4:
    "landed_price_cents = price + shipping when shipping is known; null
    otherwise" -- uses `is not None` rather than truthiness so a genuine
    free-shipping offer (`shipping_cents == 0`) still counts as known."""
    if offer.price_cents is None:
        return None, None
    if offer.shipping_cents is not None:
        landed = offer.price_cents + offer.shipping_cents
        return landed, landed
    return offer.price_cents, None


def _settle(book, sighting: Sighting, open_deal: deals_store.OpenDeal) -> str:
    """Checks an unpublished deal against this sighting and applies the verdict."""
    offer = sighting.offer
    price = landed_price_cents(offer)[0] if open_deal.lane == "USED" else offer.price_cents
    ctx = deals_store.build_confirm_context(
        book.cur, book=book, open_deal=open_deal, offer_id=sighting.offer_id,
        confirming_observation_id=sighting.observed_id, confirming_observed_at=sighting.observed_at,
        confirming_page_type=sighting.page_type.value, confirming_price_cents=price,
        confirming_quality=sighting.quality, confirming_quality_reasons=sighting.reasons,
        confirming_retailer_sku=sighting.listing.retailer_sku, confirming_offer_key=offer.offer_key,
        confirming_condition=offer.condition.value, confirming_seller_key=offer.seller_key,
        confirming_variant_key_observed=sighting.variant_key,
        confirming_unit_count=offer.unit_count,
        category_floor_cents=sighting.category_floor_cents,
        confirming_claimed_reference_cents=offer.claimed_reference_cents,
    )
    result = confirm_candidate(ctx)
    book.apply_confirm(
        deal_id=open_deal.id, confirming_observation_id=sighting.observed_id, result=result, ctx=ctx
    )
    return result.status if result.status != "REJECTED" else f"REJECTED:{result.reject_reason}"


def _detect(book, sighting: Sighting) -> tuple[DealCandidate, dict] | None:
    """The deal this sighting supports, with the columns that go with it."""
    offer = sighting.offer
    context = book.offer_context(sighting.offer_id)

    if context["condition_group"] != "NEW":
        reference_cents = book.current_new(context["variant_id"], sighting.offer_id)
        candidate = detect_used_vs_current_new(
            condition=offer.condition, availability=offer.availability,
            landed_price_cents=landed_price_cents(offer)[0], current_new_reference_cents=reference_cents,
            category=sighting.category, rules=book.rules(),
        )
        return (candidate, {"reference_kind": "CURRENT_NEW", "reference_detail": {}}) if candidate else None

    verified = book.verified_reference(sighting.offer_id)
    candidate = None
    columns: dict = {
        "claimed_reference_cents": offer.claimed_reference_cents,
        "claimed_reference_kind": offer.claimed_reference_kind.value if offer.claimed_reference_kind else None,
        "claimed_inflated": compute_claimed_inflated(
            offer.claimed_reference_cents, verified.cents if verified else None
        ),
    }
    if verified is not None:
        candidate = detect_deep_discount_new(
            condition=offer.condition, availability=offer.availability, price_cents=offer.price_cents,
            verified_reference_cents=verified.cents, category=sighting.category, rules=book.rules(),
        )
        columns.update(reference_kind=verified.kind, reference_detail=verified.detail)
    if candidate is None:
        candidate = detect_deep_discount_claimed(
            condition=offer.condition, price_cents=offer.price_cents,
            claimed_reference_cents=offer.claimed_reference_cents, on_clearance=offer.on_clearance,
            has_verified_reference=verified is not None, category=sighting.category, rules=book.rules(),
        )
        if candidate is not None:
            columns.update(reference_kind="RETAILER_CLAIMED", reference_detail={})
    return (candidate, columns) if candidate else None


def _open_new_deal(
    book, sighting: Sighting, *, retailer_id: int, listing_url: str, skip_confirm_task_enqueue: bool
) -> DealAction:
    detected = _detect(book, sighting)
    if detected is None:
        return DealAction(kind="none")
    candidate, columns = detected
    open_deal = book.create_candidate(
        offer_id=sighting.offer_id, candidate=candidate, detected_observation_id=sighting.observed_id,
        detected_via="PRODUCT_PAGE", detected_at=sighting.observed_at, **columns,
    )
    status = _settle(book, sighting, open_deal)
    if status == "WAIT" and not skip_confirm_task_enqueue:
        book.enqueue_confirm(
            retailer_id=retailer_id, deal_id=open_deal.id, url=listing_url,
            category_hint=sighting.hint_category or sighting.category, detected_at=sighting.observed_at,
        )
    return DealAction(kind="candidate_created", deal_id=open_deal.id, confirm_status=status)


def _recheck_active(book, sighting: Sighting) -> DealAction | None:
    """H2/L1: refresh or expire a published deal against the current reference."""
    for rule in _RULES:
        open_deal = book.find_open(sighting.offer_id, rule)
        if open_deal is None or open_deal.status != "ACTIVE":
            continue
        item_price, landed_price = landed_price_cents(sighting.offer)
        if item_price is None:
            continue
        # USED_VS_CURRENT_NEW compares and stores the landed price (detect.py);
        # the other rules use the item price.
        compare_price = landed_price if (rule == "USED_VS_CURRENT_NEW" and landed_price is not None) else item_price
        result = deals_store.refresh_or_expire_active_deal(
            book.cur, book=book, open_deal=open_deal, offer_id=sighting.offer_id, observation_id=sighting.observed_id,
            compare_price_cents=compare_price, landed_price_cents=landed_price,
            availability=sighting.offer.availability.value,
            confirming_claimed_reference_cents=sighting.offer.claimed_reference_cents,
        )
        return DealAction(kind=result.action, deal_id=open_deal.id, confirm_status=result.expire_reason)
    return None


def _settle_pending(book, sighting: Sighting) -> DealAction | None:
    """Settles an unpublished deal. None means a new one may be opened."""
    for rule in _RULES:
        open_deal = book.find_open(sighting.offer_id, rule)
        if open_deal is None or open_deal.status not in deals_store.PENDING_STATUSES:
            continue
        if open_deal.detected_observation_id == sighting.observed_id or sighting.offer.price_cents is None:
            continue
        limit = timedelta(hours=book.confirm_stale_hours())
        if sighting.observed_at - open_deal.detected_at > limit:
            book.reject_pending(deal_id=open_deal.id, reason="confirm_stale")
            return None
        status = _settle(book, sighting, open_deal)
        # The stored sighting was of a different identity (an old grid row);
        # this one stands on its own.
        if status == "REJECTED:variant_mismatch":
            return None
        return DealAction(kind="confirmed", deal_id=open_deal.id, confirm_status=status)
    return None


def apply_sighting(
    book, sighting: Sighting, *, retailer_id: int, listing_url: str, skip_confirm_task_enqueue: bool
) -> list[DealAction]:
    availability = sighting.offer.availability
    if availability == Availability.UNKNOWN:
        # The store did not say. That is no sell-out, so a published deal is
        # still price-checked, but nothing is opened or confirmed on it.
        if sighting.quality != "OK" or not book.has_open(sighting.offer_id):
            return []
        rechecked = _recheck_active(book, sighting)
        return [rechecked] if rechecked is not None else []
    if availability not in _BUYABLE:
        reason = "sold_out" if availability == Availability.OUT_OF_STOCK else "stock_unknown"
        return [
            DealAction(kind="expired", deal_id=deal_id, confirm_status=reason)
            if status == "EXPIRED"
            else DealAction(kind="closed", deal_id=deal_id, confirm_status=status)
            for deal_id, status in book.close_open(sighting.offer_id, reason)
        ]

    # One query instead of six for the usual offer, which has no open deal.
    has_open_deal = book.has_open(sighting.offer_id)
    actions: list[DealAction] = []
    if has_open_deal and sighting.quality == "OK":
        rechecked = _recheck_active(book, sighting)
        if rechecked is not None:
            actions.append(rechecked)
            if rechecked.kind != "expired":
                return actions

    settled = _settle_pending(book, sighting) if has_open_deal else None
    if settled is not None:
        return actions + [settled]

    if sighting.quality == "OK" and sighting.offer.price_cents is not None:
        opened = _open_new_deal(
            book, sighting, retailer_id=retailer_id, listing_url=listing_url,
            skip_confirm_task_enqueue=skip_confirm_task_enqueue,
        )
        actions.append(opened)
    return actions
