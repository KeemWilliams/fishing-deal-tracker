"""The public deal rules applied to one captured card. Pure: no database.

The was/MSRP price is the store's own claim, so this is the CLAIMED lane: the
same threshold, per-category minimum saving, price band and 85/95% checks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from fpt.core.classify import APPAREL, OTHER, classify
from fpt.core.models import Availability, Condition
from fpt.deals.confirm import ConfirmContext, confirm_candidate
from fpt.deals.detect import detect_deep_discount_claimed, lowest_discount_pct, min_saving_cents
from fpt.pipeline.validate import ObservationContext, ObservationInput, validate_observation
from fpt.private_lane.stores import safe_url, store_for_host

_CODE_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


@dataclass(frozen=True)
class Capture:
    id: int
    host: str
    product_url: str
    title: str
    variant_label: str | None
    condition: str
    currency: str
    price_cents: int
    was_price_cents: int | None
    captured_at: datetime
    raw: dict


@dataclass(frozen=True)
class Card:
    """A capture whose store and fields have been checked."""

    store_slug: str
    product_url: str
    variant_label: str
    category: str
    claimed_kind: str
    brand: str | None
    image_url: str | None
    listing_url: str | None
    retailer_product_code: str | None
    category_label: str | None
    flag_label: str | None
    price_source: str | None


@dataclass(frozen=True)
class Verdict:
    status: str  # "ACTIVE" | "HELD" | "REJECTED"
    discount_pct: float
    reason: str | None = None
    held_since: datetime | None = None


class NotADeal(Exception):
    """`card` is set when the item is identified, so a deal it already has can be closed."""

    def __init__(self, reason: str, card: Card | None = None):
        super().__init__(reason)
        self.reason = reason
        self.card = card


def _text(raw: dict, key: str, limit: int = 200) -> str | None:
    value = raw.get(key)
    return value[:limit] if isinstance(value, str) and value else None


def read_card(capture: Capture) -> Card:
    """Raises `NotADeal` when the capture is not from the store it says it is."""
    store = store_for_host(capture.host)
    claimed_store = capture.raw.get("store_slug")
    if store is None:
        raise NotADeal("unknown_store")
    if claimed_store is not None and claimed_store != store.slug:
        raise NotADeal("store_host_mismatch")
    product_url = safe_url(capture.product_url, store.domain)
    if product_url is None:
        raise NotADeal("unsafe_product_url")

    label = _text(capture.raw, "category_label")
    code = capture.raw.get("retailer_product_code")
    source = capture.raw.get("price_source")
    return Card(
        store_slug=store.slug,
        product_url=product_url.split("#", 1)[0],
        variant_label=capture.variant_label or "",
        category=classify(capture.title, label) or OTHER,
        claimed_kind="MSRP" if capture.raw.get("was_price_label") == "msrp" else "WAS",
        brand=_text(capture.raw, "brand", 100),
        image_url=safe_url(capture.raw.get("image_url"), store.domain),
        listing_url=safe_url(capture.raw.get("listing_url"), store.domain),
        retailer_product_code=code if isinstance(code, str) and _CODE_RE.fullmatch(code) else None,
        category_label=label,
        flag_label=_text(capture.raw, "flag_label", 100),
        price_source=source if source in ("dom", "jsonld") else None,
    )


def evaluate(
    capture: Capture, card: Card, *, held_since: datetime | None, rules: dict, bands: dict,
    held_limit_hours: int,
) -> Verdict:
    """`held_since`: when this item was first seen too deep to show, if it still is."""
    if capture.condition != Condition.NEW.value:
        raise NotADeal("not_new", card)
    if card.category == APPAREL:
        raise NotADeal("apparel", card)
    if capture.was_price_cents is None:
        raise NotADeal("no_claimed_reference", card)

    quality = validate_observation(
        ObservationInput(
            price_cents=capture.price_cents, currency=capture.currency, category=card.category,
            claimed_reference_cents=capture.was_price_cents, on_clearance=True, unit_count=None,
            variant_key_observed=None, availability=Availability.IN_STOCK,
            condition_wording_mapped=True, is_used_page_type=False,
        ),
        ObservationContext(), category_bands=bands,
    )
    if quality.quality != "OK":
        raise NotADeal(quality.reasons[0], card)

    candidate = detect_deep_discount_claimed(
        condition=Condition.NEW, price_cents=capture.price_cents,
        claimed_reference_cents=capture.was_price_cents, on_clearance=True,
        has_verified_reference=False, category=card.category, rules=rules,
    )
    if candidate is None:
        raise NotADeal("below_deal_threshold", card)

    now = capture.captured_at
    if held_since is None or now - held_since > timedelta(hours=held_limit_hours):
        held_since = now
    # Both sightings are of one stored item, so the identity checks compare equal.
    result = confirm_candidate(
        ConfirmContext(
            detected_at=held_since, confirming_observed_at=now,
            detected_via="PRODUCT_PAGE", confirming_page_type="CLEARANCE_LISTING",
            detected_retailer_sku=card.product_url, confirming_retailer_sku=card.product_url,
            detected_offer_key="capture", confirming_offer_key="capture",
            detected_condition=capture.condition, confirming_condition=capture.condition,
            detected_seller_key=card.store_slug, confirming_seller_key=card.store_slug,
            detected_variant_key_observed=None, confirming_variant_key_observed=None,
            listing_variant_key_observed=None, detected_unit_count=None,
            confirming_unit_count=None, listing_unit_count=None,
            confirming_quality="OK", confirming_quality_reasons=[],
            detected_price_cents=capture.price_cents, confirming_price_cents=capture.price_cents,
            recomputed_discount_pct=candidate.discount_pct,
            recomputed_reference_variant_key=None, recomputed_reference_condition_group="NEW",
            offer_variant_key=None, offer_condition_group="NEW",
            confirming_price_cents_for_floor=capture.price_cents,
            category_floor_cents=(bands.get(card.category) or {}).get("floor_cents"),
            reference_cents=capture.was_price_cents,
            second_sighting_min_hours=(rules.get("confirm") or {}).get("second_sighting_min_hours", 6),
            min_discount_pct=lowest_discount_pct(rules),
            min_saving_cents=min_saving_cents(rules, card.category),
            publish_on_first_sight_upper_pct=rules.get("publish_on_first_sight_upper_pct", 85.0),
            implausible_discount_pct=rules.get("implausible_discount_pct", 95.0),
        )
    )
    if result.status == "WAIT":
        return Verdict("HELD", candidate.discount_pct, "needs_second_sighting", held_since)
    return Verdict(result.status, candidate.discount_pct, result.reject_reason)
