"""Turns pending `page_captures` rows into `private_deals` rows.

Writes only those two tables: never listings, offers, price_observations or
deals, which is what keeps captures out of everything the public export reads.
Captures from other stores without the listing marker stay pending.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row

from fpt.deals.detect import load_deal_rules
from fpt.deals.expiry_config import load_expiry_config
from fpt.pipeline.validate import load_category_bands
from fpt.private_lane.rules import Capture, Card, NotADeal, Verdict, evaluate, read_card
from fpt.private_lane.stores import STORES

logger = logging.getLogger(__name__)

_PENDING_SQL = """
SELECT id, host, product_url, title_raw AS title, variant_label_raw AS variant_label,
       condition, currency, current_price_cents AS price_cents, was_price_cents,
       captured_at, raw
FROM page_captures
WHERE status = 'PENDING_REVIEW'
  AND (raw->>'source' = 'listing_capture' OR host = ANY(%(hosts)s) OR host LIKE ANY(%(subdomains)s))
ORDER BY captured_at, id
FOR UPDATE SKIP LOCKED
"""


@dataclass
class ProcessResult:
    processed: int = 0
    outcomes: Counter = field(default_factory=Counter)  # "active", "held", "ignored:<reason>", ...
    errors: int = 0


def _find(cur, card: Card) -> dict | None:
    cur.execute(
        "SELECT status, discount_pct, held_since, last_seen_at FROM private_deals "
        "WHERE store_slug = %s AND product_url = %s AND variant_label = %s",
        (card.store_slug, card.product_url, card.variant_label),
    )
    return cur.fetchone()


def _upsert(cur, capture: Capture, card: Card, verdict: Verdict) -> None:
    row = {
        **asdict(card),
        "capture_id": capture.id,
        "title": capture.title,
        "price_cents": capture.price_cents,
        "claimed_reference_cents": capture.was_price_cents,
        "claimed_reference_kind": card.claimed_kind,
        "discount_pct": verdict.discount_pct,
        "status": verdict.status,
        "status_reason": verdict.reason,
        "held_since": verdict.held_since,
        "seen_at": capture.captured_at,
    }
    cur.execute(
        """
        INSERT INTO private_deals (
          capture_id, store_slug, product_url, variant_label, title, brand, category, price_cents,
          claimed_reference_cents, claimed_reference_kind, discount_pct, status, status_reason,
          image_url, listing_url, retailer_product_code, category_label, flag_label, price_source,
          held_since, first_seen_at, last_seen_at
        ) VALUES (
          %(capture_id)s, %(store_slug)s, %(product_url)s, %(variant_label)s, %(title)s, %(brand)s,
          %(category)s, %(price_cents)s, %(claimed_reference_cents)s, %(claimed_reference_kind)s,
          %(discount_pct)s, %(status)s, %(status_reason)s, %(image_url)s, %(listing_url)s,
          %(retailer_product_code)s, %(category_label)s, %(flag_label)s, %(price_source)s,
          %(held_since)s, %(seen_at)s, %(seen_at)s
        )
        ON CONFLICT (store_slug, product_url, variant_label) DO UPDATE SET
          capture_id = EXCLUDED.capture_id, title = EXCLUDED.title,
          brand = EXCLUDED.brand, category = EXCLUDED.category,
          price_cents = EXCLUDED.price_cents,
          claimed_reference_cents = EXCLUDED.claimed_reference_cents,
          claimed_reference_kind = EXCLUDED.claimed_reference_kind,
          discount_pct = EXCLUDED.discount_pct, status = EXCLUDED.status,
          status_reason = EXCLUDED.status_reason,
          image_url = COALESCE(EXCLUDED.image_url, private_deals.image_url),
          listing_url = EXCLUDED.listing_url,
          retailer_product_code = EXCLUDED.retailer_product_code,
          category_label = EXCLUDED.category_label, flag_label = EXCLUDED.flag_label,
          price_source = EXCLUDED.price_source, held_since = EXCLUDED.held_since,
          last_seen_at = EXCLUDED.last_seen_at
        """,
        row,
    )


def _close(cur, capture: Capture, card: Card, reason: str) -> None:
    """The item is on screen and no longer qualifies."""
    cur.execute(
        "UPDATE private_deals SET status = 'EXPIRED', status_reason = %s, held_since = NULL, "
        "capture_id = %s, last_seen_at = %s "
        "WHERE store_slug = %s AND product_url = %s AND variant_label = %s",
        (reason, capture.id, capture.captured_at, card.store_slug, card.product_url, card.variant_label),
    )


def _apply(cur, capture: Capture, *, rules: dict, bands: dict) -> str:
    expiry = load_expiry_config()
    card = None
    try:
        card = read_card(capture)
        existing = _find(cur, card)
        if existing and capture.captured_at < existing["last_seen_at"]:
            return "ignored:older_than_stored"

        held_since = None
        if existing and existing["status"] == "HELD":
            held_since = existing["held_since"]
        verdict = evaluate(
            capture, card, held_since=held_since, rules=rules, bands=bands,
            held_limit_hours=expiry.confirm_stale_hours,
        )
        # As on the public side, a deep deal already shown does not wait again.
        upper = rules.get("publish_on_first_sight_upper_pct", 85.0)
        if (
            verdict.status == "HELD" and existing and existing["status"] == "ACTIVE"
            and existing["discount_pct"] > upper
            and capture.captured_at - existing["last_seen_at"] <= timedelta(hours=expiry.stale_hours)
        ):
            verdict = Verdict("ACTIVE", verdict.discount_pct)
    except NotADeal as exc:
        if exc.card is not None:
            existing = _find(cur, exc.card)
            if existing and capture.captured_at >= existing["last_seen_at"]:
                _close(cur, capture, exc.card, exc.reason)
        return f"ignored:{exc.reason}"

    _upsert(cur, capture, card, verdict)
    if verdict.status == "REJECTED":
        return f"rejected:{verdict.reason}"
    return verdict.status.lower()


def process_pending_captures(conn: "psycopg.Connection") -> ProcessResult:
    """Does not commit; each capture is a savepoint, so one failure leaves only it pending."""
    rules, bands = load_deal_rules(), load_category_bands()
    hosts = [s.domain for s in STORES]
    result = ProcessResult()
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_PENDING_SQL, {"hosts": hosts, "subdomains": [f"%.{h}" for h in hosts]})
        for row in cur.fetchall():
            capture = Capture(**row)
            try:
                with conn.transaction():
                    outcome = _apply(cur, capture, rules=rules, bands=bands)
                    status = "LINKED" if outcome in ("active", "held") else "IGNORED"
                    cur.execute(
                        "UPDATE page_captures SET status = %s WHERE id = %s", (status, capture.id)
                    )
            except psycopg.Error as exc:
                logger.error(
                    "private_lane.capture_failed capture_id=%s error=%s",
                    capture.id, type(exc).__name__,
                )
                result.errors += 1
                continue
            result.processed += 1
            result.outcomes[outcome] += 1
    return result


def fetch_private_deals(conn: "psycopg.Connection", *, now: datetime) -> list[dict]:
    """ACTIVE private deals seen within the same age limit as public deals."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT pub_id AS deal_id, store_slug, title, brand, category, variant_label,
                   product_url, listing_url, image_url, retailer_product_code, price_cents,
                   claimed_reference_cents, claimed_reference_kind, is_claimed_discount,
                   discount_pct, discount_tier, category_label, flag_label, price_source,
                   first_seen_at, last_seen_at
            FROM private_deals
            WHERE status = 'ACTIVE' AND last_seen_at >= %(cutoff)s
            ORDER BY discount_pct DESC, last_seen_at DESC, id
            """,
            {"cutoff": now - timedelta(hours=load_expiry_config().stale_hours)},
        )
        return list(cur.fetchall())
