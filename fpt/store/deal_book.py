"""What the deal rules read and write, one statement at a time.

`fpt.store.deal_flow` talks only to a book, so the decisions are written once:
this class for a single offer, `fpt.store.batch_deal_book` for a whole store
page.
"""

from __future__ import annotations

from fpt.deals.expiry_config import load_expiry_config
from fpt.store import deals as deals_store


class SqlDealBook:
    def __init__(self, cur):
        self.cur = cur

    def rules(self) -> dict:
        return deals_store.load_deal_rules()

    def confirm_stale_hours(self) -> int:
        return load_expiry_config().confirm_stale_hours

    # -- reads
    def offer_context(self, offer_id: int) -> dict | None:
        return deals_store.get_offer_context(self.cur, offer_id)

    def verified_reference(self, offer_id: int):
        return deals_store.resolve_verified_reference_for_offer(self.cur, offer_id)

    def observation_identity(self, observation_id: int | None) -> dict | None:
        return deals_store.get_observation_identity(self.cur, observation_id)

    def current_new(self, variant_id: int | None, exclude_offer_id: int) -> int | None:
        return deals_store.resolve_current_new_for_variant(
            self.cur, variant_id=variant_id, exclude_offer_id=exclude_offer_id
        )

    def current_new_with_identity(self, variant_id: int | None, exclude_offer_id: int):
        return deals_store.resolve_current_new_reference_with_identity(
            self.cur, variant_id=variant_id, exclude_offer_id=exclude_offer_id
        )

    def has_open(self, offer_id: int) -> bool:
        return deals_store.has_open_deal(self.cur, offer_id=offer_id)

    def find_open(self, offer_id: int, rule: str):
        return deals_store.find_open_deal(self.cur, offer_id=offer_id, rule=rule)

    # -- writes
    def create_candidate(self, **fields):
        return deals_store.create_candidate_deal(self.cur, **fields)

    def apply_confirm(self, *, deal_id, confirming_observation_id, result, ctx) -> None:
        deals_store.apply_confirm_result(
            self.cur, deal_id=deal_id, confirming_observation_id=confirming_observation_id,
            result=result, ctx=ctx,
        )

    def refresh(self, *, deal_id, price_cents, landed_price_cents, discount_pct,
                reference_cents, observation_id) -> None:
        self.cur.execute(
            """
            UPDATE deals
            SET price_cents = %s, landed_price_cents = %s, discount_pct = %s,
                reference_cents = %s, last_confirmed_observation_id = %s
            WHERE id = %s
            """,
            (price_cents, landed_price_cents, discount_pct, reference_cents, observation_id, deal_id),
        )

    def expire(self, *, deal_id: int, reason: str) -> None:
        self.cur.execute(
            "UPDATE deals SET status = 'EXPIRED', expired_at = now(), expire_reason = %s WHERE id = %s",
            (reason, deal_id),
        )

    def close_open(self, offer_id: int, reason: str) -> list[tuple[int, str]]:
        return deals_store.close_open_deals(self.cur, offer_id=offer_id, reason=reason)

    def reject_pending(self, *, deal_id: int, reason: str) -> None:
        deals_store.reject_pending_deal(self.cur, deal_id=deal_id, reason=reason)

    def enqueue_confirm(self, **fields) -> None:
        deals_store.enqueue_confirm_task(self.cur, **fields)
