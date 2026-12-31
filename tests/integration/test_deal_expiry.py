"""36-hour expiry, 48-hour confirm_stale, and what export publishes."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import fpt.cli as cli_module
from fpt.export import queries, runner

from tests.integration._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401
from tests.integration._harness import (
    get_retailer_id, insert_deal, insert_observation, seed_brand, seed_crawl_task,
    seed_listing, seed_offer, seed_product_variant, seed_seller,
)


def _seed_deal(conn, *, seen_hours_ago: float, status: str = "ACTIVE", detected_hours_ago: float | None = None) -> int:
    cur = conn.cursor()
    uid = uuid.uuid4().hex[:10]
    url = f"https://www.tacklewarehouse.com/{uid}"
    observed_at = datetime.now(timezone.utc) - timedelta(hours=seen_hours_ago)
    retailer_id = get_retailer_id(cur, "tackle_warehouse")
    _, variant_id = seed_product_variant(
        cur, brand_id=seed_brand(cur, f"Brand-{uid}"), slug=f"rod-{uid}", category="rod",
        model_key=f"m-{uid}", variant_key=f"vk-{uid}", label="7ft",
    )
    listing_id = seed_listing(
        cur, retailer_id=retailer_id, retailer_sku=uid, url=url, title_raw="Rod", variant_label_raw="7ft",
        attributes_raw={}, attributes_norm={}, gtin14=[], unit_count=None, variant_id=variant_id,
        variant_key_observed=f"vk-{uid}",
    )
    offer_id = seed_offer(
        cur, listing_id=listing_id, offer_key=uid, condition="NEW",
        seller_id=seed_seller(cur, retailer_id=retailer_id, seller_key=uid, seller_type="FIRST_PARTY"),
    )
    obs_id = insert_observation(
        cur, offer_id=offer_id, task_kind="CONFIRM", observed_at=observed_at, price_cents=4000,
        on_clearance=True, availability="IN_STOCK", quality="OK", reasons=[],
        crawl_task_id=seed_crawl_task(
            cur, retailer_id=retailer_id, kind="CONFIRM", page_type="PRODUCT", url=url, dedupe_key=uid
        ),
    )
    deal_id = insert_deal(
        cur, offer_id=offer_id, rule="DEEP_DISCOUNT_CLAIMED", lane="CLAIMED", status=status,
        detected_observation_id=obs_id, detected_via="PRODUCT_PAGE", price_cents=4000,
        confirming_observation_id=obs_id if status == "ACTIVE" else None,
        reference_kind="RETAILER_CLAIMED", reference_cents=10000, discount_pct=60.0,
        claimed_reference_cents=10000, claimed_reference_kind="WAS",
    )
    if detected_hours_ago is not None:
        cur.execute(
            "UPDATE deals SET detected_at = now() - make_interval(hours => %s) WHERE id = %s",
            (detected_hours_ago, deal_id),
        )
    return deal_id


def _state(conn, deal_id):
    return conn.execute(
        "SELECT status, expire_reason, reject_reason FROM deals WHERE id = %s", (deal_id,)
    ).fetchone()


def _no_stores(monkeypatch):
    monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [])


def test_tick_expires_at_36_hours(fresh_db, monkeypatch):
    _no_stores(monkeypatch)
    old = _seed_deal(fresh_db, seen_hours_ago=37)
    recent = _seed_deal(fresh_db, seen_hours_ago=35)

    summary = cli_module.run_tick(resolver=RESOLVER, sleep_fn=lambda s: None)

    assert _state(fresh_db, old) == ("EXPIRED", "not_observed", None)
    assert _state(fresh_db, recent)[0] == "ACTIVE"
    assert summary["deals_swept"] == {"expired": 1, "confirm_stale": 0}


def test_blocked_store_does_not_extend_old_deals(fresh_db, monkeypatch):
    old = _seed_deal(fresh_db, seen_hours_ago=40)
    monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [{
        "slug": "tackle_warehouse", "base_url": "https://www.tacklewarehouse.com",
        "allowed_hosts": ["www.tacklewarehouse.com"], "policy": {"min_delay_s": 0.001, "jitter_s": 0},
    }])
    monkeypatch.setattr(cli_module, "_discovery_pages_for", lambda slug, **_: [
        {"page_type": "CLEARANCE_LISTING", "url": "https://www.tacklewarehouse.com/c.html"}
    ])

    class _Blocked:
        def fetch(self, request, egress, user_agent, timeout_s):
            from fpt.core.models import FetchResponse

            return FetchResponse(
                request=request, status=403, final_url=request.url, headers={}, body=b"denied",
                elapsed_ms=1, fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="x",
            )

    cli_module.run_tick(fetcher=_Blocked(), resolver=RESOLVER, sleep_fn=lambda s: None)

    assert _state(fresh_db, old) == ("EXPIRED", "not_observed", None)


@pytest.mark.parametrize("status", ["CONFIRMING", "CANDIDATE"])
def test_unconfirmed_deals_are_rejected_after_48_hours(fresh_db, monkeypatch, status):
    _no_stores(monkeypatch)
    stuck = _seed_deal(fresh_db, seen_hours_ago=49, status=status, detected_hours_ago=49)
    waiting = _seed_deal(fresh_db, seen_hours_ago=47, status=status, detected_hours_ago=47)

    cli_module.run_tick(resolver=RESOLVER, sleep_fn=lambda s: None)

    assert _state(fresh_db, stuck) == ("REJECTED", None, "confirm_stale")
    assert _state(fresh_db, waiting)[0] == status


def test_export_query_hides_old_deals_even_without_a_sweep(fresh_db):
    _seed_deal(fresh_db, seen_hours_ago=37)
    _seed_deal(fresh_db, seen_hours_ago=35)

    _, feed, _ = runner.build_export_documents(fresh_db, generated_at=datetime.now(timezone.utc))

    assert len(feed["deals"]) == 1


def _export(monkeypatch, tmp_path) -> int:
    monkeypatch.setenv("EXPORT_STORAGE_BACKEND", "local")
    monkeypatch.setenv("EXPORT_LOCAL_DIR", str(tmp_path))
    return cli_module.main(["export"])


def _latest(tmp_path, name):
    return json.loads((tmp_path / "latest" / name).read_text(encoding="utf-8"))


def test_crawls_failing_for_over_36_hours_publishes_an_empty_feed(fresh_db, monkeypatch, tmp_path):
    deal = _seed_deal(fresh_db, seen_hours_ago=37)
    fresh_db.execute("UPDATE crawl_tasks SET finished_at = now() - interval '37 hours'")

    assert _export(monkeypatch, tmp_path) == 0

    assert _state(fresh_db, deal)[0] == "EXPIRED"  # export sweeps before it builds
    assert _latest(tmp_path, "deals.json")["deals"] == []
    assert all(r["stale"] for r in _latest(tmp_path, "meta.json")["retailers"])


@pytest.mark.parametrize("kept", [0, 1])
def test_feed_missing_fresh_deals_is_refused(fresh_db, monkeypatch, tmp_path, kept):
    for _ in range(4):
        _seed_deal(fresh_db, seen_hours_ago=1)
    real = queries.fetch_active_deal_rows
    monkeypatch.setattr(queries, "fetch_active_deal_rows", lambda conn, **kw: real(conn, **kw)[:kept])

    assert _export(monkeypatch, tmp_path) == 1
    assert not (tmp_path / "latest").exists()


def test_stale_stores_with_fresh_deals_still_publish(fresh_db, monkeypatch, tmp_path):
    _seed_deal(fresh_db, seen_hours_ago=20)
    fresh_db.execute("UPDATE crawl_tasks SET finished_at = now() - interval '20 hours'")

    assert _export(monkeypatch, tmp_path) == 0
    assert len(_latest(tmp_path, "deals.json")["deals"]) == 1
