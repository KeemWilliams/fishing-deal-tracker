"""What the two enrollment paths share."""

from __future__ import annotations

from dataclasses import dataclass, field

# Architecture doc 5.1: "upsert tracked_urls (source DISCOVERY_CLEARANCE, TTL 120d)".
DISCOVERY_TTL_DAYS = 120
FAST_TRACK_MIN_IMPLIED_DISCOUNT_PCT = 45.0
FAST_TRACK_PRIORITY = 15
NORMAL_ENROLL_PRIORITY = 40


def implied_discount_pct(price_cents: int | None, claimed_reference_cents: int | None) -> float | None:
    if price_cents is None or claimed_reference_cents is None or claimed_reference_cents <= 0:
        return None
    return round((1 - (price_cents / claimed_reference_cents)) * 100, 2)


@dataclass
class EnrollOutcome:
    discovery_hit_ids: list[int] = field(default_factory=list)
    tasks_enqueued: int = 0
    items_capped: int = 0
    items_unsafe: int = 0
    unsafe_reasons: list[str] = field(default_factory=list)
    items_skipped: int = 0
    skip_reasons: list[str] = field(default_factory=list)
