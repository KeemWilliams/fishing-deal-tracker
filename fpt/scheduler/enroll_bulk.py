"""One discovery sweep written in a fixed number of statements. Same results as
the per-item path in `fpt.scheduler.enroller`."""

from __future__ import annotations

from datetime import timedelta

from fpt.fetch.url_safety import check_url_safety
from fpt.scheduler.enroll_types import (
    DISCOVERY_TTL_DAYS,
    FAST_TRACK_MIN_IMPLIED_DISCOUNT_PCT,
    FAST_TRACK_PRIORITY,
    NORMAL_ENROLL_PRIORITY,
    EnrollOutcome,
    implied_discount_pct,
)
from fpt.store.bulk import rows_param


def enroll_in_bulk(
    cur, *, retailer_id, discovery_page_id, source, category_hint, crawl_task_id, discovered,
    seen_at, tracked_url_cap, allowed_hosts, resolver, skip_enroll_urls,
) -> EnrollOutcome:
    outcome = EnrollOutcome()
    if not discovered:
        return outcome
    cur.execute("SELECT count(*) FROM tracked_urls WHERE retailer_id = %s AND enabled", (retailer_id,))
    enabled_count = cur.fetchone()[0]
    cur.execute(
        "SELECT url, id, enabled, expires_at IS NOT NULL FROM tracked_urls "
        "WHERE retailer_id = %s AND url = ANY(%s)",
        (retailer_id, [item.product_url for item in discovered]),
    )
    stored = {url: (tracked_id, enabled, expires) for url, tracked_id, enabled, expires in cur.fetchall()}

    # Decided item by item, in order, so the cap falls where it always did.
    hits, new_urls, renew_ids, tasks = [], {}, set(), {}
    for item in discovered:
        implied = implied_discount_pct(item.price_cents, item.claimed_reference_cents)
        url = item.product_url
        hits.append({
            "url": None, "title_raw": item.title_raw, "price_cents": item.price_cents,
            "price_is_range": item.price_is_range,
            "claimed_reference_cents": item.claimed_reference_cents,
            "claimed_reference_kind": (
                item.claimed_reference_kind.value if item.claimed_reference_kind else None
            ),
            "implied_discount_pct": implied,
            "condition_hint": item.condition_hint.value if item.condition_hint else None,
        })
        safety = check_url_safety(url, allowed_hosts=allowed_hosts, resolver=resolver)
        if not safety.allowed:
            outcome.items_unsafe += 1
            outcome.unsafe_reasons.append(safety.reason or "unsafe_url")
            continue
        if tracked_url_cap is not None and enabled_count >= tracked_url_cap:
            outcome.items_capped += 1
            continue

        item_category = item.category_hint or category_hint
        hits[-1]["url"] = url
        was_new = url not in stored and url not in new_urls
        if was_new:
            new_urls[url] = item_category
            enabled_count += 1
        elif url in stored:
            tracked_id, enabled, expires = stored[url]
            if expires:
                renew_ids.add(tracked_id)
                if not enabled:
                    enabled_count += 1
                    stored[url] = (tracked_id, True, expires)

        fast_track = implied is not None and implied >= FAST_TRACK_MIN_IMPLIED_DISCOUNT_PCT
        if (was_new or fast_track) and url not in skip_enroll_urls:
            tasks.setdefault(url, {
                "url": url, "category": item_category,
                "priority": FAST_TRACK_PRIORITY if fast_track else NORMAL_ENROLL_PRIORITY,
                "dedupe_key": f"ENROLL:{retailer_id}:{url}",
            })

    expires_at = seen_at + timedelta(days=DISCOVERY_TTL_DAYS)
    ids = {url: row[0] for url, row in stored.items()}
    if renew_ids:
        cur.execute(
            "UPDATE tracked_urls SET expires_at = %s, enabled = true WHERE id = ANY(%s)",
            (expires_at, sorted(renew_ids)),
        )
    if new_urls:
        cur.execute(
            """
            INSERT INTO tracked_urls (retailer_id, url, category_hint, source, expires_at)
            SELECT %s, url, category_hint, %s, %s
            FROM jsonb_to_recordset(%s::jsonb) AS r(url text, category_hint text)
            RETURNING url, id
            """,
            (retailer_id, source, expires_at,
             rows_param([{"url": u, "category_hint": c} for u, c in new_urls.items()])),
        )
        ids.update(dict(cur.fetchall()))

    for hit in hits:
        hit["tracked_url_id"] = ids[hit["url"]] if hit["url"] else None
    cur.execute(
        """
        INSERT INTO discovery_hits (
            discovery_page_id, crawl_task_id, tracked_url_id, title_raw, price_cents,
            price_is_range, claimed_reference_cents, claimed_reference_kind,
            implied_discount_pct, condition_hint, seen_at
        )
        SELECT %s, %s, tracked_url_id, title_raw, price_cents, price_is_range,
            claimed_reference_cents, claimed_reference_kind, implied_discount_pct,
            condition_hint, %s
        FROM jsonb_to_recordset(%s::jsonb) AS r(tracked_url_id bigint, title_raw text,
            price_cents int, price_is_range boolean, claimed_reference_cents int,
            claimed_reference_kind text, implied_discount_pct numeric, condition_hint text)
        RETURNING id
        """,
        (discovery_page_id, crawl_task_id, seen_at, rows_param(hits)),
    )
    outcome.discovery_hit_ids = [row[0] for row in cur.fetchall()]

    if tasks:
        cur.execute(
            """
            INSERT INTO crawl_tasks (
                retailer_id, kind, priority, page_type, url, params, dedupe_key, status, not_before
            )
            SELECT %s, 'ENROLL', priority, 'PRODUCT', url,
                jsonb_build_object('category_hint', category), dedupe_key, 'QUEUED', %s
            FROM jsonb_to_recordset(%s::jsonb)
                AS r(url text, category text, priority smallint, dedupe_key text)
            ON CONFLICT (dedupe_key) WHERE status IN ('QUEUED', 'LEASED') DO NOTHING
            RETURNING id
            """,
            (retailer_id, seen_at, rows_param(list(tasks.values()))),
        )
        outcome.tasks_enqueued = len(cur.fetchall())
    return outcome
