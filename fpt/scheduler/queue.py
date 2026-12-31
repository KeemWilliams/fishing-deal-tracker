"""Drains QUEUED `crawl_tasks` for one retailer within its rate-limit
budget (architecture doc 5.2 worker rules), fetching PRODUCT pages for
ENROLL/CONFIRM/HOT/BASELINE tasks and ingesting the result through
`fpt.store.pipeline.ingest_parsed_listing`.

This is the second half of the enroll -> confirm loop:
`fpt/scheduler/enroller.py` turns discovery rows into QUEUED ENROLL tasks
and `fpt/store/pipeline.py` enqueues a QUEUED CONFIRM task the moment a
CANDIDATE deal is created; this module is what actually performs those
fetches. There is no separate always-on worker process in this MVP (see
fpt/cli.py's stated scope) -- `fpt tick` calls this once per enabled
retailer, per run.

Rate limiting: after every fetch attempt this sleeps
`limiter.next_delay_s()`. Due times and admission use the run's `RunClock`.

Each task is its own transaction, so a killed run keeps every finished task and
leaves the rest QUEUED.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable
from urllib.parse import urlparse

from fpt.core.models import PageType, ResponseOutcome
from fpt.fetch.blocks import detect_block_or_empty
from fpt.fetch.redact import redact
from fpt.fetch.robots import RobotsGate
from fpt.deals.expiry_config import load_expiry_config
from fpt.fetch.url_safety import UnsafeUrlError, fetch_safely
from fpt.scheduler.limiter import RetailerLimiter
from fpt.scheduler.run_clock import RunClock
from fpt.store.pipeline import ingest_parsed_listing

logger = logging.getLogger(__name__)

# Task kinds this drainer will ever lease. DISCOVERY tasks are not leased
# here -- fpt/cli.py's tick still fetches discovery pages directly (see
# its own docstring) and calls fpt/scheduler/enroller.py inline; only the
# PRODUCT-page follow-up work (ENROLL/CONFIRM/HOT/BASELINE) goes through
# this queue.
_DRAINABLE_KINDS = ("CONFIRM", "ENROLL", "HOT", "BASELINE")


class _QueuedTask:
    """Minimal duck-typed `CrawlTask` (fpt/adapters/base.py's Protocol) so
    `adapter.build_request()` can be called against a leased queue row
    without a real scheduler object."""

    def __init__(self, task_id: int, url: str, page_type: PageType, params: dict):
        self.id = task_id
        self.url = url
        self.page_type = page_type
        self.params = params


def expire_overdue_confirm_tasks(cur, *, retailer_id: int, now: datetime) -> int:
    """Architecture 5.2 item 3 / 6.4: a CONFIRM task past its `deadline`
    that never got fetched EXPIRES, and the candidate it would have
    confirmed is REJECTED (`confirm_deadline_missed`) rather than left
    open forever. Migration 014's CHECK explicitly allows REJECTED without
    a confirming_observation_id for exactly this path.

    Tasks queued under the old 3 hour deadline are first given the current
    one, so a run 12 hours later does not reject them unseen."""
    cur.execute(
        """
        UPDATE crawl_tasks t SET deadline = d.detected_at + make_interval(hours => %(hours)s)
        FROM deals d
        WHERE d.id = t.deal_id AND t.retailer_id = %(retailer_id)s
          AND t.kind = 'CONFIRM' AND t.status = 'QUEUED'
          AND d.status IN ('CANDIDATE', 'CONFIRMING', 'HELD_REVIEW')
          AND t.deadline < d.detected_at + make_interval(hours => %(hours)s)
        """,
        {"hours": load_expiry_config().confirm_stale_hours, "retailer_id": retailer_id},
    )
    cur.execute(
        """
        UPDATE crawl_tasks SET status = 'EXPIRED', finished_at = %s
        WHERE retailer_id = %s AND kind = 'CONFIRM' AND status = 'QUEUED' AND deadline < %s
        RETURNING deal_id
        """,
        (now, retailer_id, now),
    )
    deal_ids = [row[0] for row in cur.fetchall() if row[0] is not None]
    for deal_id in deal_ids:
        cur.execute(
            "UPDATE deals SET status = 'REJECTED', reject_reason = 'confirm_deadline_missed' "
            "WHERE id = %s AND status IN ('CANDIDATE', 'CONFIRMING')",
            (deal_id,),
        )
    return len(deal_ids)


_FETCHED = "fetched"
_NOT_FETCHED = "not_fetched"
_STOP = "stop"


def _run_task(
    conn, cur, row, *, result, now: datetime, retailer_id: int, retailer_slug: str, base_url: str,
    adapter, fetcher, egress, limiter: RetailerLimiter, robots_gate: RobotsGate, allowed_hosts,
    user_agent: str, timeout_s: float, resolver,
) -> str:
    """Fetches and ingests one leased row. Returns _FETCHED when a request was
    made (the caller must then wait), _NOT_FETCHED, or _STOP."""
    task_id, kind, page_type_value, url, params = row
    params = params or {}
    logger.info(
        "queue.task_selected retailer=%s task_id=%s kind=%s url=%s", retailer_slug, task_id, kind, url
    )

    admitted, reason = limiter.can_admit(kind, now=now)
    if not admitted:
        if reason in ("hourly_cap", "daily_cap"):
            # Non-reserve-eligible kinds (ENROLL/BASELINE) exhausted
            # their share -- SKIPPED_BUDGET, re-planned on a later
            # sweep (architecture 5.2 item 3). Try the next task; a
            # lower-priority one of a different kind may still fit.
            cur.execute(
                "UPDATE crawl_tasks SET status = 'SKIPPED_BUDGET', finished_at = %s WHERE id = %s",
                (now, task_id),
            )
            result.tasks.append({"task_id": task_id, "kind": kind, "url": url, "status": "SKIPPED_BUDGET"})
            logger.info(
                "queue.task_outcome retailer=%s task_id=%s kind=%s status=SKIPPED_BUDGET reason=%s",
                retailer_slug, task_id, kind, reason,
            )
            return _NOT_FETCHED
        # breaker_open / disabled / delay_not_elapsed: nothing else
        # will succeed this tick for this retailer -- stop draining.
        logger.info("queue.drain_stopped retailer=%s reason=%s", retailer_slug, reason)
        return _STOP

    # Security review M2: robots.txt admission, checked for THIS
    # task's actual path, before every single fetch -- not just once
    # per retailer per tick.
    parsed_url = urlparse(url)
    path = parsed_url.path + (f"?{parsed_url.query}" if parsed_url.query else "")
    robots_check = robots_gate.admits(
        retailer_slug=retailer_slug, base_url=base_url, path=path or "/",
        fetcher=fetcher, egress=egress, user_agent=user_agent, timeout_s=timeout_s,
        allowed_hosts=allowed_hosts, resolver=resolver,
    )
    if not robots_check.allowed:
        cur.execute(
            "UPDATE crawl_tasks SET status = 'SKIPPED_ROBOTS', finished_at = %s WHERE id = %s",
            (now, task_id),
        )
        result.tasks.append(
            {"task_id": task_id, "kind": kind, "url": url, "status": "SKIPPED_ROBOTS", "reason": robots_check.reason}
        )
        logger.info(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=SKIPPED_ROBOTS reason=%s",
            retailer_slug, task_id, kind, robots_check.reason,
        )
        return _NOT_FETCHED

    cur.execute("UPDATE crawl_tasks SET status = 'LEASED' WHERE id = %s", (task_id,))
    page_type = PageType(page_type_value)
    task = _QueuedTask(task_id, url, page_type, params)
    request = adapter.build_request(task)

    try:
        # Security review M3: SSRF guard on both the request URL and
        # the fetch's final_url (after any redirects).
        response = fetch_safely(
            fetcher, request, egress, user_agent, timeout_s,
            allowed_hosts=allowed_hosts, resolver=resolver,
        )
    except UnsafeUrlError as exc:
        cur.execute(
            "UPDATE crawl_tasks SET status = 'FAILED', finished_at = %s, attempts = attempts + 1 WHERE id = %s",
            (now, task_id),
        )
        result.tasks.append(
            {"task_id": task_id, "kind": kind, "url": url, "status": "FAILED", "error": f"unsafe_url:{exc.reason}"}
        )
        logger.warning(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=FAILED reason=unsafe_url:%s",
            retailer_slug, task_id, kind, exc.reason,
        )
        return _FETCHED
    except Exception as exc:  # noqa: BLE001 - a transport failure must not abort the tick
        cur.execute(
            "UPDATE crawl_tasks SET status = 'FAILED', finished_at = %s, attempts = attempts + 1 WHERE id = %s",
            (now, task_id),
        )
        limiter.record_request(now=now)
        result.tasks.append({"task_id": task_id, "kind": kind, "url": url, "status": "FAILED", "error": redact(str(exc))})
        logger.warning(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=FAILED error=%s",
            retailer_slug, task_id, kind, redact(str(exc)),
        )
        return _FETCHED

    limiter.record_request(now=now)

    if response.status in (403, 429):
        limiter.record_outcome(blocked=True, now=now)
        cur.execute(
            "UPDATE crawl_tasks SET status = 'DONE', outcome = 'BLOCKED', finished_at = %s, "
            "attempts = attempts + 1 WHERE id = %s",
            (now, task_id),
        )
        result.tasks.append({"task_id": task_id, "kind": kind, "url": url, "outcome": "BLOCKED"})
        logger.warning("queue.drain_stopped retailer=%s reason=http_%s", retailer_slug, response.status)
        return _STOP

    sentinels = tuple(adapter.content_sentinels(page_type))
    block_check = detect_block_or_empty(
        status=response.status, body=response.body, final_url=response.final_url,
        request_url=request.url, sentinels=sentinels,
    )
    limiter.record_outcome(blocked=block_check.outcome == ResponseOutcome.BLOCKED, now=now)

    task_result = {"task_id": task_id, "kind": kind, "url": url, "outcome": block_check.outcome.value}

    # Diagnostic instrumentation (mission item 1): every fetch's HTTP
    # status, resolved outcome, and block signature (when any) is
    # logged here -- this is the one place that can distinguish
    # "fetched fine but 0 listings parsed" from "blocked/empty before
    # parsing ever ran", which is invisible in `run.py tick`'s
    # end-of-run JSON summary alone.
    logger.info(
        "queue.fetch_result retailer=%s task_id=%s kind=%s url=%s http_status=%s outcome=%s block_signature=%s",
        retailer_slug, task_id, kind, url, response.status, block_check.outcome.value, block_check.block_signature,
    )

    if block_check.outcome != ResponseOutcome.OK:
        # BLOCKED/EMPTY/etc: never parsed, never persisted (same guard
        # as fpt/cli.py's discovery-page loop and fpt/store/pipeline.py's
        # scope note) -- just record the fetch attempt.
        cur.execute(
            "UPDATE crawl_tasks SET status = 'DONE', outcome = %s, finished_at = %s, attempts = attempts + 1 WHERE id = %s",
            (block_check.outcome.value, now, task_id),
        )
        result.tasks.append(task_result)
        logger.warning(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=DONE outcome=%s "
            "reason=no_observation_written:non_ok_fetch",
            retailer_slug, task_id, kind, block_check.outcome.value,
        )
        return _FETCHED

    # Robustness review M4: a hostile or malformed page (deeply nested
    # JSON/HTML, a pathological regex target) must never crash the
    # whole tick -- one bad PRODUCT page is a FAILED task, not a
    # process-ending exception.
    try:
        parse_result = adapter.parse(response)
    except RecursionError:
        cur.execute(
            "UPDATE crawl_tasks SET status = 'FAILED', outcome = 'STRUCTURE_CHANGED', finished_at = %s, "
            "attempts = attempts + 1 WHERE id = %s",
            (now, task_id),
        )
        result.tasks.append({"task_id": task_id, "kind": kind, "url": url, "status": "FAILED", "error": "recursion_limit_exceeded"})
        logger.error(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=FAILED error=recursion_limit_exceeded",
            retailer_slug, task_id, kind,
        )
        return _FETCHED
    except Exception as exc:  # noqa: BLE001 - same rationale as above
        cur.execute(
            "UPDATE crawl_tasks SET status = 'FAILED', outcome = 'STRUCTURE_CHANGED', finished_at = %s, "
            "attempts = attempts + 1 WHERE id = %s",
            (now, task_id),
        )
        result.tasks.append({"task_id": task_id, "kind": kind, "url": url, "status": "FAILED", "error": redact(str(exc))})
        logger.error(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=FAILED error=%s",
            retailer_slug, task_id, kind, redact(str(exc)),
        )
        return _FETCHED

    task_result["listing_count"] = len(parse_result.listings)
    category = params.get("category_hint", "other")
    if not parse_result.listings:
        logger.warning(
            "queue.task_outcome retailer=%s task_id=%s kind=%s status=DONE outcome=OK "
            "reason=no_observation_written:zero_listings_parsed",
            retailer_slug, task_id, kind,
        )
    ingested = []
    for listing in parse_result.listings:
        ingest_outcome = ingest_parsed_listing(
            conn, retailer_id=retailer_id, retailer_slug=retailer_slug, category=category,
            listing=listing, response=response, adapter_version=adapter.adapter_version,
            task_kind=kind, crawl_task_id=task_id,
        )
        if ingest_outcome.listing_id is None:
            logger.warning(
                "queue.task_outcome retailer=%s task_id=%s kind=%s sku=%s status=DONE outcome=OK "
                "reason=no_observation_written:%s",
                retailer_slug, task_id, kind, listing.retailer_sku, ingest_outcome.rejected_reason,
            )
        ingested.append(
            {
                "listing_id": ingest_outcome.listing_id,
                "observations": len(ingest_outcome.observations),
                "deal_actions": [a.kind for a in ingest_outcome.deal_actions],
            }
        )
        logger.info(
            "queue.ingested retailer=%s task_id=%s kind=%s sku=%s observations=%d deal_actions=%s",
            retailer_slug, task_id, kind, listing.retailer_sku, len(ingest_outcome.observations),
            [a.kind for a in ingest_outcome.deal_actions],
        )
    task_result["ingested"] = ingested

    cur.execute(
        "UPDATE crawl_tasks SET status = 'DONE', outcome = 'OK', finished_at = %s, attempts = attempts + 1 WHERE id = %s",
        (now, task_id),
    )
    result.tasks.append(task_result)
    return _FETCHED


@dataclass
class DrainResult:
    tasks: list[dict] = field(default_factory=list)


def drain_retailer_queue(
    conn,
    *,
    retailer_id: int,
    retailer_slug: str,
    base_url: str,
    adapter,
    fetcher,
    egress,
    limiter: RetailerLimiter,
    robots_gate: RobotsGate,
    allowed_hosts,
    user_agent: str,
    timeout_s: float,
    now: datetime,
    resolver=None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_tasks: int = 50,
    clock: RunClock | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> DrainResult:
    if clock is None:
        clock = RunClock(lambda: now)
    cur = conn.cursor()
    with conn.transaction():
        expired = expire_overdue_confirm_tasks(cur, retailer_id=retailer_id, now=clock.now())
    if expired:
        logger.info("queue.expired_confirm_tasks retailer=%s count=%d", retailer_slug, expired)

    result = DrainResult()
    leased_count = 0

    for _ in range(max_tasks):
        if should_stop():
            logger.warning("queue.drain_stopped retailer=%s reason=tick_deadline", retailer_slug)
            break
        due_at = clock.now()
        cur.execute(
            """
            SELECT id, kind, page_type, url, params
            FROM crawl_tasks
            WHERE retailer_id = %s AND status = 'QUEUED' AND not_before <= %s
              AND kind = ANY(%s)
            ORDER BY priority ASC, not_before ASC
            LIMIT 1
            """,
            (retailer_id, due_at, list(_DRAINABLE_KINDS)),
        )
        row = cur.fetchone()
        if row is None:
            break
        leased_count += 1
        with conn.transaction():
            step = _run_task(
                conn, cur, row, result=result, now=due_at, retailer_id=retailer_id,
                retailer_slug=retailer_slug, base_url=base_url, adapter=adapter, fetcher=fetcher,
                egress=egress, limiter=limiter, robots_gate=robots_gate, allowed_hosts=allowed_hosts,
                user_agent=user_agent, timeout_s=timeout_s, resolver=resolver,
            )
        if step == _STOP:
            break
        if step == _FETCHED:
            clock.sleep(limiter.next_delay_s(), sleep_fn)

    logger.info("queue.drain_complete retailer=%s leased=%d tasks=%d", retailer_slug, leased_count, len(result.tasks))
    return result
