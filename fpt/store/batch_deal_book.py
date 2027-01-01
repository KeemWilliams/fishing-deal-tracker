"""A deal book for every offer of one store page.

`load` reads all the deal state the rules can ask for in a fixed number of
queries, the writes are collected in memory, and `flush` applies them in a
fixed number of statements. Call `load` after the page's observations are
stored: a price history includes today's price.
"""

from __future__ import annotations

from dataclasses import replace

from fpt.core import store_config
from fpt.deals.references import (
    CrossRetailerCandidate,
    NonClearanceDay,
    resolve_cross_retailer_new,
    resolve_own_history_median,
    resolve_verified_reference,
)
from fpt.store import deals as deals_store
from fpt.store.bulk import rows_param
from fpt.store.deal_book import SqlDealBook

_OPEN = ("CANDIDATE", "CONFIRMING", "ACTIVE", "HELD_REVIEW")
_CHANGE_FIELDS = (
    "status", "confirming_observation_id", "last_confirmed_observation_id", "price_cents",
    "landed_price_cents", "discount_pct", "reference_cents", "expire_reason", "reject_reason",
)


class BatchDealBook(SqlDealBook):
    def __init__(self, cur):
        super().__init__(cur)
        self._rules = super().rules()
        self._stale_hours = super().confirm_stale_hours()
        self._contexts: dict[int, dict] = {}
        self._history: dict[int, list[NonClearanceDay]] = {}
        self._cross: dict[int, list[CrossRetailerCandidate]] = {}
        self._open: dict[int, list[deals_store.OpenDeal]] = {}  # newest first
        self._identities: dict[int, dict] = {}
        self._new: dict[int, dict] = {}      # temporary (negative) id -> row to insert
        self._changes: dict[int, dict] = {}  # stored deal id -> columns to change
        self._close_tasks: set[int] = set()

    def rules(self) -> dict:
        return self._rules

    def confirm_stale_hours(self) -> int:
        return self._stale_hours

    # -- prefetch
    def load(self, offer_ids: list[int], identities: dict[int, dict]) -> None:
        """`identities` are those of the observations just stored."""
        self._identities.update(identities)
        if not offer_ids:
            return
        self._load_contexts(offer_ids)
        self._load_open_deals(offer_ids)
        self._load_history(offer_ids)
        self._load_cross_retailer()

    def _load_contexts(self, offer_ids: list[int]) -> None:
        self.cur.execute(
            """
            SELECT o.id, o.condition_group, l.variant_id, l.id, l.match_status,
                   s.seller_type, l.retailer_id, l.unit_count, l.variant_key_observed, p.category
            FROM offers o
            JOIN listings l ON l.id = o.listing_id
            JOIN sellers s ON s.id = o.seller_id
            LEFT JOIN product_variants pv ON pv.id = l.variant_id
            LEFT JOIN products p ON p.id = pv.product_id
            WHERE o.id = ANY(%s)
            """,
            (offer_ids,),
        )
        names = ("condition_group", "variant_id", "listing_id", "match_status", "seller_type",
                 "retailer_id", "unit_count", "variant_key_observed", "category")
        for row in self.cur.fetchall():
            self._contexts[row[0]] = dict(zip(names, row[1:]))

    def _load_open_deals(self, offer_ids: list[int]) -> None:
        self.cur.execute(
            """
            SELECT d.offer_id, d.id, d.rule, d.lane, d.detected_observation_id, d.detected_at,
                   d.detected_via, d.price_cents, d.status, d.discount_pct,
                   po.variant_key_observed, po.unit_count
            FROM deals d JOIN price_observations po ON po.id = d.detected_observation_id
            WHERE d.offer_id = ANY(%s) AND d.status = ANY(%s)
            ORDER BY d.detected_at DESC
            """,
            (offer_ids, list(_OPEN)),
        )
        for row in self.cur.fetchall():
            deal = deals_store.OpenDeal(
                id=row[1], rule=row[2], lane=row[3], detected_observation_id=row[4],
                detected_at=row[5], detected_via=row[6], price_cents=row[7], status=row[8],
                discount_pct=float(row[9]),
            )
            self._open.setdefault(row[0], []).append(deal)
            self._identities[row[4]] = {"variant_key_observed": row[10], "unit_count": row[11]}

    def _load_history(self, offer_ids: list[int]) -> None:
        self.cur.execute(
            f"""
            SELECT DISTINCT ON (offer_id, observed_date_et) offer_id, observed_date_et, price_cents
            FROM price_observations
            WHERE offer_id = ANY(%s) AND quality = 'OK' AND NOT on_clearance
              AND observed_date_et >= (CURRENT_DATE - %s::int)
              AND {deals_store.NOT_CLEARANCE_ONLY_STORE_SQL}
            ORDER BY offer_id, observed_date_et, observed_at DESC
            """,
            (offer_ids, deals_store._OWN_HISTORY_WINDOW_DAYS, deals_store.CLEARANCE_ONLY_RETAILERS),
        )
        for offer_id, day, price_cents in self.cur.fetchall():
            self._history.setdefault(offer_id, []).append(
                NonClearanceDay(day=day, price_cents=price_cents)
            )

    def _load_cross_retailer(self) -> None:
        """`resolve_cross_retailer` for every offer at once, same guards."""
        wanted = [
            {"offer_id": offer_id, "variant_id": ctx["variant_id"],
             "unit_count": ctx["unit_count"], "category": ctx["category"]}
            for offer_id, ctx in self._contexts.items()
            if ctx["variant_id"] is not None and ctx["unit_count"] is not None
            and ctx["condition_group"] == "NEW"
        ]
        if not wanted:
            return
        self.cur.execute(
            """
            SELECT DISTINCT ON (q.offer_id, l2.retailer_id)
              q.offer_id, r2.slug, l2.match_status, po2.price_cents, l2.variant_key_observed,
              l2.unit_count
            FROM jsonb_to_recordset(%(wanted)s::jsonb)
              AS q(offer_id bigint, variant_id bigint, unit_count int, category text)
            JOIN listings l2 ON l2.variant_id = q.variant_id AND l2.unit_count = q.unit_count
            JOIN offers o2 ON o2.listing_id = l2.id AND o2.condition_group = 'NEW' AND o2.is_active
            JOIN sellers s2 ON s2.id = o2.seller_id AND s2.seller_type = 'FIRST_PARTY'
            JOIN retailers r2 ON r2.id = l2.retailer_id AND r2.slug = ANY(%(stores)s)
            JOIN product_variants pv2 ON pv2.id = l2.variant_id
            JOIN products p2 ON p2.id = pv2.product_id
            JOIN LATERAL (
              SELECT price_cents, observed_at
              FROM price_observations po
              WHERE po.offer_id = o2.id AND po.quality = 'OK' AND po.availability = 'IN_STOCK'
                AND po.observed_at >= now() - (%(days)s::text || ' days')::interval
              ORDER BY po.observed_at DESC LIMIT 1
            ) po2 ON true
            WHERE o2.id != q.offer_id
              AND (q.category IS NULL OR p2.category = q.category)
              AND NOT EXISTS (
                SELECT 1 FROM match_candidates mc
                WHERE mc.listing_id = l2.id AND mc.variant_id = l2.variant_id
                  AND mc.reason = 'gtin_attr_conflict'
              )
            ORDER BY q.offer_id, l2.retailer_id, po2.observed_at DESC
            """,
            {"wanted": rows_param(wanted), "days": deals_store._CROSS_RETAILER_MAX_AGE_DAYS,
             "stores": store_config.enabled_slugs()},
        )
        for offer_id, slug, match_status, price, variant_key, unit_count in self.cur.fetchall():
            self._cross.setdefault(offer_id, []).append(CrossRetailerCandidate(
                retailer_slug=slug, price_cents=price, is_r1_quality=False,
                match_status=match_status, variant_key_observed=variant_key, unit_count=unit_count,
            ))

    # -- reads
    def offer_context(self, offer_id: int) -> dict | None:
        return self._contexts.get(offer_id)

    def verified_reference(self, offer_id: int):
        if offer_id not in self._contexts:
            return None
        return resolve_verified_reference(
            own_history=resolve_own_history_median(self._history.get(offer_id, [])),
            cross_retailer=resolve_cross_retailer_new(self._cross.get(offer_id, [])),
        )

    def observation_identity(self, observation_id: int | None) -> dict | None:
        return self._identities.get(observation_id)

    def has_open(self, offer_id: int) -> bool:
        return bool(self._open.get(offer_id))

    def find_open(self, offer_id: int, rule: str):
        return next((d for d in self._open.get(offer_id, []) if d.rule == rule), None)

    # -- buffered writes
    def create_candidate(self, *, offer_id, candidate, detected_observation_id, detected_via,
                         reference_kind, reference_detail, detected_at,
                         claimed_reference_cents=None, claimed_reference_kind=None,
                         claimed_inflated=None):
        existing = self.find_open(offer_id, candidate.rule)
        if existing is not None:
            return existing
        temp_id = -(len(self._new) + 1)
        self._new[temp_id] = {
            "offer_id": offer_id, "rule": candidate.rule, "lane": candidate.lane,
            "status": "CONFIRMING", "detected_observation_id": detected_observation_id,
            "detected_via": detected_via, "price_cents": candidate.price_cents,
            "reference_kind": reference_kind, "reference_cents": candidate.reference_cents,
            "reference_detail": reference_detail,
            "claimed_reference_cents": claimed_reference_cents,
            "claimed_reference_kind": claimed_reference_kind, "claimed_inflated": claimed_inflated,
            "discount_pct": candidate.discount_pct, "detected_at": detected_at,
        }
        deal = deals_store.OpenDeal(
            id=temp_id, rule=candidate.rule, lane=candidate.lane,
            detected_observation_id=detected_observation_id, detected_at=detected_at,
            detected_via=detected_via, price_cents=candidate.price_cents, status="CONFIRMING",
        )
        self._open.setdefault(offer_id, []).insert(0, deal)
        return deal

    def _set(self, deal_id: int, **columns) -> None:
        """Records new column values and keeps the open-deal state in step."""
        target = self._new[deal_id] if deal_id < 0 else self._changes.setdefault(deal_id, {})
        target.update(columns)
        for deals in self._open.values():
            for position, deal in enumerate(deals):
                if deal.id != deal_id:
                    continue
                if columns["status"] in _OPEN:
                    deals[position] = replace(deal, status=columns["status"])
                else:
                    del deals[position]
                return

    def apply_confirm(self, *, deal_id, confirming_observation_id, result, ctx) -> None:
        if result.status == "WAIT":
            self._set(deal_id, status="CONFIRMING")
            return
        columns = {"status": result.status, "confirming_observation_id": confirming_observation_id}
        if result.status == "ACTIVE":
            columns.update(
                last_confirmed_observation_id=confirming_observation_id, clear_hold=True, confirmed=True,
            )
            if ctx:
                checked = {
                    "price_cents": ctx.confirming_price_cents,
                    "discount_pct": ctx.recomputed_discount_pct,
                    "reference_cents": ctx.reference_cents,
                }
                columns.update({name: value for name, value in checked.items() if value is not None})
        else:
            columns["reject_reason"] = result.reject_reason
        self._set(deal_id, **columns)
        self._close_task(deal_id)

    def refresh(self, *, deal_id, price_cents, landed_price_cents, discount_pct,
                reference_cents, observation_id) -> None:
        self._set(
            deal_id, status="ACTIVE", price_cents=price_cents, landed_price_cents=landed_price_cents,
            set_landed=True, discount_pct=discount_pct, reference_cents=reference_cents,
            last_confirmed_observation_id=observation_id,
        )

    def expire(self, *, deal_id: int, reason: str) -> None:
        self._set(deal_id, status="EXPIRED", expired=True, expire_reason=reason)

    def close_open(self, offer_id: int, reason: str) -> list[tuple[int, str]]:
        closed = []
        for deal in sorted(self._open.get(offer_id, []), key=lambda d: d.status != "ACTIVE"):
            if deal.status == "ACTIVE":
                self.expire(deal_id=deal.id, reason=reason)
                closed.append((deal.id, "EXPIRED"))
            else:
                self.reject_pending(deal_id=deal.id, reason=reason)
                closed.append((deal.id, "REJECTED"))
        return closed

    def reject_pending(self, *, deal_id: int, reason: str) -> None:
        self._set(deal_id, status="REJECTED", reject_reason=reason)
        self._close_task(deal_id)

    def enqueue_confirm(self, **fields) -> None:
        raise NotImplementedError("a store page is its own second sighting; nothing is queued")

    def _close_task(self, deal_id: int) -> None:
        if deal_id > 0:  # a deal not stored yet has no task
            self._close_tasks.add(deal_id)

    def flush(self) -> dict[int, int]:
        """Writes everything. Returns temporary id -> stored id for new deals.
        Changes go first: closing a deal frees its (offer, rule) slot."""
        self._flush_changes()
        ids = self._flush_new()
        if self._close_tasks:
            self.cur.execute(
                "UPDATE crawl_tasks SET status = 'EXPIRED', finished_at = now() "
                "WHERE deal_id = ANY(%s) AND kind = 'CONFIRM' AND status = 'QUEUED'",
                (sorted(self._close_tasks),),
            )
        return ids

    def _flush_changes(self) -> None:
        if not self._changes:
            return
        flags = ("set_landed", "clear_hold", "confirmed", "expired")
        rows = [
            {"id": deal_id, **{name: columns.get(name) for name in _CHANGE_FIELDS},
             **{name: columns.get(name, False) for name in flags}}
            for deal_id, columns in self._changes.items()
        ]
        self.cur.execute(
            """
            UPDATE deals d SET
              status = r.status,
              confirming_observation_id = COALESCE(r.confirming_observation_id, d.confirming_observation_id),
              last_confirmed_observation_id =
                COALESCE(r.last_confirmed_observation_id, d.last_confirmed_observation_id),
              price_cents = COALESCE(r.price_cents, d.price_cents),
              landed_price_cents = CASE WHEN r.set_landed THEN r.landed_price_cents ELSE d.landed_price_cents END,
              discount_pct = COALESCE(r.discount_pct, d.discount_pct),
              reference_cents = COALESCE(r.reference_cents, d.reference_cents),
              hold_reason = CASE WHEN r.clear_hold THEN NULL ELSE d.hold_reason END,
              confirmed_at = CASE WHEN r.confirmed THEN now() ELSE d.confirmed_at END,
              expired_at = CASE WHEN r.expired THEN now() ELSE d.expired_at END,
              expire_reason = COALESCE(r.expire_reason, d.expire_reason),
              reject_reason = COALESCE(r.reject_reason, d.reject_reason)
            FROM jsonb_to_recordset(%s::jsonb) AS r(
              id bigint, status text, confirming_observation_id bigint,
              last_confirmed_observation_id bigint, price_cents int, landed_price_cents int,
              discount_pct numeric, reference_cents int, expire_reason text, reject_reason text,
              set_landed boolean, clear_hold boolean, confirmed boolean, expired boolean)
            WHERE d.id = r.id
            """,
            (rows_param(rows),),
        )

    def _flush_new(self) -> dict[int, int]:
        if not self._new:
            return {}
        rows = [
            {"confirming_observation_id": None, "last_confirmed_observation_id": None,
             "reject_reason": None, "confirmed": False, **row}
            for row in self._new.values()
        ]
        self.cur.execute(
            """
            INSERT INTO deals (
              offer_id, rule, lane, status, detected_observation_id, confirming_observation_id,
              last_confirmed_observation_id, detected_via, price_cents, reference_kind,
              reference_cents, reference_detail, claimed_reference_cents, claimed_reference_kind,
              claimed_inflated, discount_pct, reject_reason, detected_at, confirmed_at
            )
            SELECT offer_id, rule, lane, status, detected_observation_id, confirming_observation_id,
              last_confirmed_observation_id, detected_via, price_cents, reference_kind,
              reference_cents, reference_detail, claimed_reference_cents, claimed_reference_kind,
              claimed_inflated, discount_pct, reject_reason, detected_at,
              CASE WHEN confirmed THEN now() END
            FROM jsonb_to_recordset(%s::jsonb) AS r(
              offer_id bigint, rule text, lane text, status text, detected_observation_id bigint,
              confirming_observation_id bigint, last_confirmed_observation_id bigint,
              detected_via text, price_cents int, reference_kind text, reference_cents int,
              reference_detail jsonb, claimed_reference_cents int, claimed_reference_kind text,
              claimed_inflated boolean, discount_pct numeric, reject_reason text,
              detected_at timestamptz, confirmed boolean)
            RETURNING id, offer_id, rule
            """,
            (rows_param(rows),),
        )
        stored = {(offer_id, rule): deal_id for deal_id, offer_id, rule in self.cur.fetchall()}
        return {temp: stored[(row["offer_id"], row["rule"])] for temp, row in self._new.items()}
