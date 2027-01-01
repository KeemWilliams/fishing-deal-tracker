"""Read-only SQL for the feed export (architecture doc section 3.4).

Every function here takes an open `psycopg.Connection` and returns plain
dicts/lists -- no ORM, matching the rest of this codebase (`fpt/db.py` is
intentionally schema-agnostic; this module is the one place in the export
package that knows the deal/catalog schema). Nothing here writes -- the
export process is read-only against the production database, which is why
`fpt export` can run on a read replica or with a read-only role in the
future without code changes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg.rows import dict_row

from fpt.core import store_config
from fpt.deals.detect import load_deal_rules, lowest_discount_pct
from fpt.deals.expiry_config import load_expiry_config

_RETAILER_META_SQL = """
SELECT
  r.slug,
  r.name,
  r.enabled,
  r.breaker_open_until,
  -- BUG FIX (2026-09-13, real-Neon incident: a crawl succeeded <1h ago and
  -- wrote 1413 observations, yet the export's staleness gate said "all
  -- retailers stale (no successful fetch in 12h)" for every retailer,
  -- always): `fetch_log` and `retailer_health_hourly` are never written
  -- by ANY fetch path in this codebase (confirmed live: both tables have
  -- zero rows) -- this is not specific to the listing-ingest confirmation
  -- path added in fpt/scheduler/listing_ingest.py, it has never worked for
  -- ANY retailer. `crawl_tasks` IS reliably written on every real fetch --
  -- DISCOVERY, ENROLL, CONFIRM, and BASELINE all insert a row via
  -- `fpt.store.observations.get_or_create_crawl_task`, which defaults to
  -- `status='DONE', outcome='OK', finished_at=now()` -- so this now reads
  -- that instead, with `fetch_log` kept as a COALESCE'd first choice in
  -- case a future change starts populating it (never removes that seam,
  -- just stops depending on it being the ONLY source of truth).
  COALESCE(
    (SELECT max(fl.fetched_at) FROM fetch_log fl
       WHERE fl.retailer_id = r.id AND fl.outcome = 'OK'),
    (SELECT max(ct.finished_at) FROM crawl_tasks ct
       WHERE ct.retailer_id = r.id AND ct.status = 'DONE' AND ct.outcome = 'OK')
  ) AS last_successful_fetch_at,
  -- The store's listing was refused or failed since it was last read (the tick
  -- writes a BLOCKED or FAILED discovery row), so it is not up to date
  -- whatever its age.
  COALESCE(
    (SELECT max(ct.finished_at) FROM crawl_tasks ct
       WHERE ct.retailer_id = r.id AND ct.kind = 'DISCOVERY'
         AND (ct.outcome = 'BLOCKED' OR ct.status = 'FAILED'))
    > COALESCE((SELECT max(ct.finished_at) FROM crawl_tasks ct
       WHERE ct.retailer_id = r.id AND ct.kind = 'DISCOVERY' AND ct.outcome = 'OK'), '-infinity'),
    false
  ) AS listing_failed,
  (SELECT max(dp.last_swept_at) FROM discovery_pages dp
     WHERE dp.retailer_id = r.id) AS last_discovery_sweep_at,
  (SELECT COALESCE(sum(h.fetched), 0) FROM retailer_health_hourly h
     WHERE h.retailer_id = r.id AND h.hour_utc >= now() - interval '24 hours') AS fetched_24h,
  (SELECT COALESCE(sum(h.blocked), 0) FROM retailer_health_hourly h
     WHERE h.retailer_id = r.id AND h.hour_utc >= now() - interval '24 hours') AS blocked_24h
FROM retailers r
WHERE r.slug = ANY(%(stores)s)
ORDER BY r.slug;
"""

_ACTIVE_OFFER_COUNT_SQL = """
SELECT count(*) AS n FROM offers o
JOIN listings l ON l.id = o.listing_id
JOIN retailers r ON r.id = l.retailer_id
WHERE o.is_active AND r.slug = ANY(%(stores)s);
"""

# Only ACTIVE deals are ever exported -- this is the "only confirmed deals"
# publish rule. ACTIVE is reached only via the two-fetch confirmation path
# (fpt/deals/confirm.py); CANDIDATE/CONFIRMING/HELD_REVIEW/REJECTED/EXPIRED
# never leave this query. `min_pct`/`below_pct` select the tier: the main
# feed and the 30-49.99% file never share a deal. The explicit `confirming_observation_id IS NOT
# NULL` guard is belt-and-suspenders with the status filter: per the
# store-layer's in-progress migration 014, a confirmed/ACTIVE deal must
# always carry a confirming observation, but the export never trusts status
# alone for a fact this cheap to re-check at read time.
#
# M1 REVERSED (2026-09-13, explicit instruction: "CLAIMED-lane deals ...
# must still appear in the feed"): this query used to add
# `AND d.lane != 'CLAIMED'` here, hiding every retailer-claimed-reference
# deal from the public feed. With the listing-ingest confirmation path
# (fpt/scheduler/listing_ingest.py) now the primary source of ACTIVE
# deals for the Shopify brand/collection retailers -- and those deals
# reaching ACTIVE almost exclusively via CLAIMED lane, since a brand-new
# offer has no own-history/cross-retailer VERIFIED reference yet -- that
# filter suppressed the entire feed (0 ACTIVE deals published against 25
# real ACTIVE deals in the DB, live-confirmed against Neon). CLAIMED-lane
# deals are still confirmed against the SAME 50%+ discount threshold and
# the same C1-C10 confirmation checks as any other lane; only their
# REFERENCE is a retailer's own claim rather than independently verified
# -- `claimed_inflated`/`claimed_reference` are already surfaced in the
# published deal (fpt/export/build.py's `build_deal`) so the site can (and
# should) label that distinction for the shopper, not hide the deal.
#
# L2: a USED/OPEN_BOX/REFURB deal is excluded whenever shipping is unknown
# for its most recent observation -- an unknown-shipping used item's total
# cost to the buyer cannot be verified against the 50% claim, so it must
# not be published as one (a NEW/CLAIMED deal's shipping is not part of its
# own discount math and is unaffected by this guard).
# True when the deal's reference price came from a store that is switched off
# (`stores` are the enabled ones). `deals` is aliased `d`.
#   1. A cross-retailer reference records its store.
#   2. A used deal records none, and a recheck replaces `reference_cents`
#      without replacing the record. So: a disabled store asked exactly this
#      price for the variant, new, and no enabled store ever did. A claimed
#      deal still quoting its own claim is not affected.
_DISABLED_REFERENCE_SQL = """
(
  (d.reference_kind = 'CROSS_RETAILER_NEW'
   AND NOT COALESCE(d.reference_detail->>'retailer' = ANY(%(stores)s), false))
  OR (
    NOT (d.lane = 'CLAIMED' AND d.reference_cents IS NOT DISTINCT FROM d.claimed_reference_cents)
    AND EXISTS (
      SELECT 1
      FROM offers ro
      JOIN listings rl ON rl.id = ro.listing_id
      JOIN listings nl ON nl.variant_id = rl.variant_id
      JOIN retailers nr ON nr.id = nl.retailer_id AND NOT nr.slug = ANY(%(stores)s)
      JOIN offers no ON no.listing_id = nl.id AND no.condition_group = 'NEW'
      JOIN price_observations np ON np.offer_id = no.id AND np.quality = 'OK'
        AND np.observed_date_et >= CURRENT_DATE - 90
        AND d.reference_cents IN (np.price_cents, np.price_cents + np.shipping_cents)
      WHERE ro.id = d.offer_id
        AND NOT EXISTS (
          SELECT 1
          FROM listings el
          JOIN retailers er ON er.id = el.retailer_id AND er.slug = ANY(%(stores)s)
          JOIN offers eo ON eo.listing_id = el.id AND eo.condition_group = 'NEW'
          JOIN price_observations ep ON ep.offer_id = eo.id AND ep.quality = 'OK'
            AND ep.observed_date_et >= CURRENT_DATE - 90
            AND d.reference_cents IN (ep.price_cents, ep.price_cents + ep.shipping_cents)
          WHERE el.variant_id = rl.variant_id
        )
    )
  )
)
"""

_ACTIVE_DEALS_SQL = """
SELECT
  d.pub_id AS deal_id,
  d.lane,
  d.rule,
  p.slug AS product_slug,
  p.name AS product_name,
  b.name AS brand,
  p.category,
  pv.pub_id AS variant_pub_id,
  pv.label AS variant_label,
  r.slug AS retailer_slug,
  r.name AS retailer_name,
  l.url AS retailer_url,
  l.image_url,
  o.condition,
  COALESCE(s.name, s.seller_key) AS seller_name,
  s.seller_type,
  d.price_cents,
  lo.shipping_cents,
  d.landed_price_cents,
  d.reference_kind,
  d.reference_cents,
  d.reference_detail,
  d.claimed_reference_kind,
  d.claimed_reference_cents,
  d.claimed_inflated,
  d.discount_pct,
  lo.availability,
  lo.stock_qty,
  d.confirmed_at,
  d.detected_at,
  lo.observed_at AS last_observed_at
FROM deals d
JOIN offers o ON o.id = d.offer_id
JOIN listings l ON l.id = o.listing_id
JOIN retailers r ON r.id = l.retailer_id
JOIN sellers s ON s.id = o.seller_id
JOIN product_variants pv ON pv.id = l.variant_id
JOIN products p ON p.id = pv.product_id
JOIN brands b ON b.id = p.brand_id
LEFT JOIN LATERAL (
  SELECT po.shipping_cents, po.availability, po.stock_qty, po.observed_at
  FROM price_observations po
  WHERE po.id = COALESCE(
    d.last_confirmed_observation_id, d.confirming_observation_id, d.detected_observation_id
  )
) lo ON true
WHERE d.status = 'ACTIVE'
  AND NOT """ + _DISABLED_REFERENCE_SQL + """
  AND NOT p.is_hidden
  AND r.slug = ANY(%(stores)s)
  AND d.discount_pct >= %(min_pct)s AND d.discount_pct < %(below_pct)s
  AND d.confirming_observation_id IS NOT NULL
  AND lo.observed_at >= %(now)s - (%(stale_hours)s::text || ' hours')::interval
  AND (d.lane != 'USED' OR lo.shipping_cents IS NOT NULL)
ORDER BY d.discount_pct DESC, d.detected_at DESC;
"""

_PRODUCTS_WITH_VARIANTS_SQL = """
SELECT
  p.slug AS product_slug,
  p.name AS product_name,
  b.name AS brand,
  p.category,
  pv.id AS variant_id,
  pv.pub_id AS variant_pub_id,
  pv.label AS variant_label,
  pv.attributes
FROM products p
JOIN brands b ON b.id = p.brand_id
JOIN product_variants pv ON pv.product_id = p.id
WHERE p.slug = ANY(%(slugs)s)
  AND EXISTS (
    SELECT 1 FROM listings l JOIN retailers r ON r.id = l.retailer_id
    WHERE l.variant_id = pv.id AND r.slug = ANY(%(stores)s)
  )
ORDER BY p.slug, pv.label;
"""

# One row per (variant, retailer, condition, seller) currently-active offer,
# carrying the most recent OK observation for that offer -- but ONLY when
# that observation is recent (L3: "product-page offers limited to recent
# observations"). Without this filter, a variant page could keep showing an
# offer whose last successful fetch was weeks ago as if it were current,
# with only the (buried) `observed_at` timestamp to notice -- this is the
# same age limit as deals and retailer health (deal_rules.yaml
# expiry.stale_hours), applied per-offer here. Used
# to build products/<slug>.json's `offers` array -- deliberately NOT
# filtered to the deal's own retailer, so the product page shows every
# retailer/condition currently and recently tracked for that variant.
_VARIANT_OFFERS_SQL = """
WITH latest_obs AS (
  SELECT DISTINCT ON (po.offer_id)
    po.offer_id, po.price_cents, po.shipping_cents, po.availability,
    po.on_clearance, po.observed_at
  FROM price_observations po
  WHERE po.quality = 'OK'
    AND po.observed_at >= now() - (%(stale_hours)s::text || ' hours')::interval
  ORDER BY po.offer_id, po.observed_at DESC
)
SELECT
  l.variant_id,
  r.slug AS retailer_slug,
  r.name AS retailer_name,
  l.url,
  l.image_url,
  o.condition,
  COALESCE(s.name, s.seller_key) AS seller_name,
  s.seller_type,
  lo.price_cents,
  lo.shipping_cents,
  lo.availability,
  lo.on_clearance,
  lo.observed_at
FROM offers o
JOIN listings l ON l.id = o.listing_id
JOIN retailers r ON r.id = l.retailer_id
JOIN sellers s ON s.id = o.seller_id
JOIN latest_obs lo ON lo.offer_id = o.id
WHERE o.is_active AND l.variant_id = ANY(%(variant_ids)s) AND r.slug = ANY(%(stores)s)
ORDER BY l.variant_id, lo.price_cents NULLS LAST;
"""

# 90-day daily price history per (variant, retailer, condition_group): the
# lowest, across offers, of each offer's last OK price of the day. A display
# aggregate only, never fed back into deal math.
#
# Read from price_observations, not the offer_daily_price materialized view:
# nothing refreshes that view in production, and refreshing it here would need
# ownership of the view, make the export write, and recompute all history.
# Only price_observations holds public prices; nothing browser-captured is
# ever written there.
_VARIANT_HISTORY_SQL = """
WITH daily AS (
  SELECT DISTINCT ON (po.offer_id, po.observed_date_et)
    l.variant_id, r.slug AS retailer_slug, o.condition_group,
    po.observed_date_et AS day, po.price_cents
  FROM listings l
  JOIN retailers r ON r.id = l.retailer_id
  JOIN offers o ON o.listing_id = l.id
  JOIN price_observations po ON po.offer_id = o.id
  WHERE l.variant_id = ANY(%(variant_ids)s)
    AND r.slug = ANY(%(stores)s)
    AND po.quality = 'OK'
    AND po.observed_date_et >= CURRENT_DATE - 90
  ORDER BY po.offer_id, po.observed_date_et, po.observed_at DESC, po.id DESC
)
SELECT variant_id, retailer_slug, condition_group, day, min(price_cents) AS price_cents
FROM daily
GROUP BY variant_id, retailer_slug, condition_group, day
ORDER BY variant_id, day, retailer_slug, condition_group;
"""


def _fetch_all(conn: "psycopg.Connection", sql: str, params: dict[str, Any] | None = None) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params or {})
        return list(cur.fetchall())


def fetch_retailer_rows(conn: "psycopg.Connection") -> list[dict]:
    """One row per enabled store. A store the database does not know yet is
    listed as never read."""
    stores = store_config.enabled_stores()
    rows = _fetch_all(conn, _RETAILER_META_SQL, {"stores": [s["slug"] for s in stores]})
    known = {row["slug"] for row in rows}
    rows += [
        {"slug": s["slug"], "name": s.get("name") or s["slug"]}
        for s in stores if s["slug"] not in known
    ]
    return sorted(rows, key=lambda row: row["slug"])


def fetch_active_offer_count(conn: "psycopg.Connection") -> int:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_ACTIVE_OFFER_COUNT_SQL, {"stores": store_config.enabled_slugs()})
        row = cur.fetchone()
        return int(row["n"]) if row else 0


# Deliberately separate from _ACTIVE_DEALS_SQL, and free of its joins, so it can
# catch that query dropping rows. USED deals are left out of both sides of the
# comparison because the feed may legitimately hide them (unknown shipping).
_FRESH_ACTIVE_COUNT_SQL = """
SELECT count(*) AS n FROM deals d
WHERE d.status = 'ACTIVE' AND d.lane != 'USED' AND d.discount_pct >= %(min_pct)s
  AND NOT """ + _DISABLED_REFERENCE_SQL + """
  -- Hidden products are left out here as in the feed query. NOT EXISTS, so a
  -- deal whose joins are broken still counts.
  AND NOT EXISTS (
    SELECT 1 FROM offers o
    JOIN listings l ON l.id = o.listing_id
    JOIN product_variants pv ON pv.id = l.variant_id
    JOIN products p ON p.id = pv.product_id
    WHERE o.id = d.offer_id AND p.is_hidden
  )
  AND NOT EXISTS (
    SELECT 1 FROM offers o
    JOIN listings l ON l.id = o.listing_id
    JOIN retailers r ON r.id = l.retailer_id
    WHERE o.id = d.offer_id AND NOT r.slug = ANY(%(stores)s)
  )
  AND EXISTS (
    SELECT 1 FROM price_observations po
    WHERE po.offer_id = d.offer_id AND po.quality = 'OK'
      AND po.observed_at >= %(now)s - (%(stale_hours)s::text || ' hours')::interval
  );
"""


def _age_limit_params(now: datetime | None) -> dict[str, Any]:
    return {
        "now": now or datetime.now(timezone.utc),
        "stale_hours": load_expiry_config().stale_hours,
        "stores": store_config.enabled_slugs(),
    }


def _main_tier_min_pct() -> float:
    return load_deal_rules().get("min_discount_pct", 50.0)


def fetch_active_deal_rows(
    conn: "psycopg.Connection", *, now: datetime | None = None, second_tier: bool = False
) -> list[dict]:
    """The main feed's deals, or with `second_tier` the ones below it."""
    main_min = _main_tier_min_pct()
    bounds = (lowest_discount_pct(load_deal_rules()), main_min) if second_tier else (main_min, 101)
    params = {**_age_limit_params(now), "min_pct": bounds[0], "below_pct": bounds[1]}
    return _fetch_all(conn, _ACTIVE_DEALS_SQL, params)


def fetch_fresh_active_deal_count(conn: "psycopg.Connection", *, now: datetime | None = None) -> int:
    params = {**_age_limit_params(now), "min_pct": _main_tier_min_pct()}
    return int(_fetch_all(conn, _FRESH_ACTIVE_COUNT_SQL, params)[0]["n"])


def fetch_products_with_variants(conn: "psycopg.Connection", slugs: list[str]) -> list[dict]:
    if not slugs:
        return []
    params = {"slugs": slugs, "stores": store_config.enabled_slugs()}
    return _fetch_all(conn, _PRODUCTS_WITH_VARIANTS_SQL, params)


def fetch_variant_offers(
    conn: "psycopg.Connection", variant_ids: list[int], *, stale_hours: int | None = None
) -> list[dict]:
    if not variant_ids:
        return []
    stale_hours = stale_hours or load_expiry_config().stale_hours
    params = {"variant_ids": variant_ids, "stale_hours": stale_hours, "stores": store_config.enabled_slugs()}
    return _fetch_all(conn, _VARIANT_OFFERS_SQL, params)


def fetch_variant_history(conn: "psycopg.Connection", variant_ids: list[int]) -> list[dict]:
    if not variant_ids:
        return []
    params = {"variant_ids": variant_ids, "stores": store_config.enabled_slugs()}
    return _fetch_all(conn, _VARIANT_HISTORY_SQL, params)
