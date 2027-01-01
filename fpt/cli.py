"""CLI entrypoint. `python -m fpt.cli tick` runs one scheduler tick.

Scope note: this task owns the scraper/adapter/deal-engine core, not the
full DB-backed scheduler (crawl_tasks, tick_runs, etc. -- architecture doc
4.1 tables, owned by the database engineer). `tick` therefore runs a
single, self-contained pass over `config/discovery_pages.yaml` and prints
a structured summary (discovered items, parsed listings, validated
observations) to stdout. If `DATABASE_URL` is set and the expected tables
already exist, it also persists price_observations -- otherwise it prints
a warning and continues in dry-run mode. This keeps the CLI runnable and
testable today, and gives the DB layer a stable seam (`fpt/db.py`,
`fpt.pipeline.validate`) to attach real persistence to without changing
this module's public behavior.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import yaml

from fpt.adapters.registry import get_adapter, registered_slugs
from fpt.core.models import PageType
from fpt.crawl_order import RefusalRecorder, classify, crawl_stores, results_by_name
from fpt.db import DatabaseUnavailable, connect, enable_incremental_commits, table_exists
from fpt.deals.expiry_config import load_expiry_config
from fpt.export.runner import run_export
from fpt.export.storage import build_storage_from_env
from fpt.fetch.blocks import detect_block_or_empty
from fpt.fetch.fixture_fetcher import ClockedFixtureFetcher, FixtureFetcher
from fpt.fetch.http_fetcher import HttpFetcher
from fpt.fetch.fetcher import EgressConfig
from fpt.fetch.redact import redact
from fpt.fetch.identity import BOT_TOKEN, BotIdentityError, bot_user_agent
from fpt.fetch.robots import RobotsGate
from fpt.fetch.url_safety import UnsafeUrlError, check_url_safety, fetch_safely
from fpt.private_lane.output import write_private_deals
from fpt.private_lane.pipeline import fetch_private_deals, process_pending_captures
from fpt.scheduler.limiter import BreakerPolicy, RetailerLimiter, RetailerPolicy, effective_min_delay_s
from fpt.scheduler.page_ingest import persist_store_page
from fpt.scheduler.queue import drain_retailer_queue
from fpt.scheduler.run_clock import RunClock
from fpt.store.backfill_categories import backfill
from fpt.store.deals import sweep_deals
from fpt.store.observations import get_or_create_crawl_task

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
_NOT_SEEDED_WARNING = "retailer not seeded in DB (see db/migrations/012); persistence skipped"

logger = logging.getLogger(__name__)

# Mission item 1 (instrumentation): `python run.py tick` previously only
# ever printed its JSON summary at the very end -- a long-running or
# cancelled Actions run showed nothing in the logs. `_configure_logging`
# wires stderr logging so every `queue.*`/`pipeline.*`/`enroller.*`
# log line (fpt/scheduler/queue.py, fpt/store/pipeline.py,
# fpt/scheduler/enroller.py) streams live. Idempotent -- safe to call more
# than once (e.g. from tests that also call `main()`), and never touches
# the root logger's level if a caller (or `pytest`'s own log capture) has
# already configured a handler, so it does not fight test log capture.
def _configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


class _FakeTask:
    def __init__(self, task_id: int, url: str, page_type: PageType):
        self.id = task_id
        self.url = url
        self.page_type = page_type
        self.params: dict = {}


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _enabled_retailers() -> list[dict]:
    data = _load_yaml(CONFIG_DIR / "retailers.yaml")
    return [r for r in (data.get("retailers") or []) if r.get("enabled")]


class UnknownOrDisabledStore(ValueError):
    """`tick --only` named a store that is not in the enabled list."""


def _least_recently_swept_first(conn, retailers: list[dict]) -> list[dict]:
    """A run can hit its deadline before the last store, so the store that has
    waited longest goes first. Never-swept stores lead; ties keep config order."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT r.slug, max(p.last_swept_at) FROM retailers r "
            "JOIN discovery_pages p ON p.retailer_id = r.id AND p.enabled GROUP BY r.slug"
        )
        swept = {slug: at for slug, at in cur.fetchall() if at is not None}
    never = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(retailers, key=lambda r: swept.get(r["slug"], never))


def _discovery_pages_from_db(conn, *, retailer_id: int, now: datetime) -> list[dict]:
    """Loads this retailer's discovery pages from the DB `discovery_pages`
    table -- the authoritative, migration-seeded source (db/migrations/
    012-019_seed_*.sql seed 20 of the 23 configured retailers; see
    db/migrations/004_discovery.up.sql for the table itself).

    A page is "due" when it has never been swept (`last_swept_at IS NULL`
    -- always due on a fresh DB) or its last sweep plus its own
    `interval_minutes` has elapsed by `now`. `discovery_pages.next_due_at`
    (migration 004) is intentionally NOT used for this check: nothing in
    this codebase ever advances it past its `DEFAULT now()` insert-time
    value, so gating on it would make every page "due" forever after
    being seeded regardless of `interval_minutes` -- the same silent
    bug shape this fix is closing, just moved one column over."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT page_type, url, category_hint, interval_minutes, max_pages, last_swept_at
            FROM discovery_pages
            WHERE retailer_id = %s AND enabled
            ORDER BY id
            """,
            (retailer_id,),
        )
        rows = cur.fetchall()

    due_pages: list[dict] = []
    for page_type, url, category_hint, interval_minutes, max_pages, last_swept_at in rows:
        if last_swept_at is not None and now < last_swept_at + timedelta(minutes=interval_minutes):
            continue
        due_pages.append(
            {
                "page_type": page_type,
                "url": url,
                "category_hint": category_hint,
                "interval_minutes": interval_minutes,
                "max_pages": max_pages,
            }
        )
    return due_pages


def _discovery_pages_for(
    retailer_slug: str,
    *,
    conn=None,
    retailer_id: int | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Discovery pages for one retailer.

    Bug fixed here (found while investigating a real tick persisting zero
    rows): this used to read ONLY `config/discovery_pages.yaml`, which
    has only ever carried tackle_warehouse's four pages. Every other
    retailer's discovery pages were instead seeded straight into the DB
    `discovery_pages` table by db/migrations/012-019_seed_*.sql (a live
    DB has rows for 20 of 23 configured retailers) -- so for ~19 enabled
    retailers `fpt tick` silently got `pages=[]` and did nothing, every
    tick, forever, with no error.

    The DB is now the authoritative source whenever one is available and
    this retailer has been resolved to a DB id (`conn` and `retailer_id`
    both given): see `_discovery_pages_from_db`. Falls back to the YAML
    file otherwise -- no live DB (dry-run / `--fixtures-manifest` /
    offline runs) or a retailer that hasn't been seeded into `retailers`
    yet -- which keeps existing offline behavior and tests unchanged.
    """
    if conn is not None and retailer_id is not None:
        return _discovery_pages_from_db(conn, retailer_id=retailer_id, now=now or datetime.now(timezone.utc))
    data = _load_yaml(CONFIG_DIR / "discovery_pages.yaml")
    return [p for p in (data.get("discovery_pages") or []) if p.get("retailer") == retailer_slug]


def _page_type_for(page_type_str: str) -> PageType:
    return PageType(page_type_str)


def _resolve_retailer_id(conn, slug: str) -> int | None:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM retailers WHERE slug = %s", (slug,))
        row = cur.fetchone()
        return row[0] if row else None


def _build_retailer_policy(policy_cfg: dict) -> RetailerPolicy:
    breaker_cfg = policy_cfg.get("breaker", {})
    return RetailerPolicy(
        min_delay_s=policy_cfg.get("min_delay_s", 10),
        jitter_s=policy_cfg.get("jitter_s", 5),
        max_requests_per_hour=policy_cfg.get("max_requests_per_hour", 90),
        max_requests_per_day=policy_cfg.get("max_requests_per_day", 1200),
        reserved_share=dict(policy_cfg.get("reserved_share", {})),
        breaker=BreakerPolicy(
            consecutive_blocks=breaker_cfg.get("consecutive_blocks", 5),
            block_rate_threshold=breaker_cfg.get("block_rate_threshold", 0.20),
            block_rate_min_sample=breaker_cfg.get("block_rate_min_sample", 20),
            cooldown_hours=breaker_cfg.get("cooldown_hours", 12),
            disable_after_trips_in_48h=breaker_cfg.get("disable_after_trips_in_48h", 2),
        ),
    )


def build_fixture_fetcher(manifest_path: str, *, now: datetime) -> ClockedFixtureFetcher:
    """First-class no-network path for `fpt tick --fixtures-manifest`
    (flagged missing by the TEST phase). See fpt/fetch/fixture_fetcher.py."""
    return ClockedFixtureFetcher(FixtureFetcher.from_manifest(manifest_path), now=now)


def run_tick(
    *,
    max_discovery_pages: int | None = None,
    use_stealth: bool = False,
    fetcher=None,
    now: datetime | None = None,
    resolver=None,
    sleep_fn: Callable[[float], None] | None = None,
    max_confirm: int | None = None,
    deadline_seconds: float | None = None,
    wall_clock: Callable[[], float] | None = None,
    clock: Callable[[], datetime] | None = None,
    only: str | None = None,
    store_gap_seconds: float = 0.0,
) -> dict:
    """`only` restricts the tick to the named enabled stores, comma separated
    (one CI matrix leg), crawled one at a time with `store_gap_seconds` between
    them (see fpt/crawl_order.py for refusals and the one retry). It
    skips the global deal sweep, which would expire other stores' deals while
    their legs are still running; `export` runs it once afterwards. Raises
    `UnknownOrDisabledStore` before any request or write.

    `max_confirm` (mission item 4, throughput): caps how many QUEUED
    ENROLL/CONFIRM/HOT/BASELINE crawl_tasks `drain_retailer_queue` will
    lease PER RETAILER, per tick -- passed straight through to that
    function's own `max_tasks` parameter (default there is 50). With N
    enabled retailers processed sequentially and a real `time.sleep`
    between every single fetch (this module's own `sleep_fn`, matching
    `RetailerLimiter`'s min_delay_s + jitter), the actual wall-clock cost
    of one tick is `O(N * max_confirm * min_delay_s)` -- 13 retailers *
    50 tasks * ~12s/task is >2 hours, which is why a real run drained only
    15 of 248 queued tasks inside a 30-minute Actions budget. Lowering
    this default is the direct fix; `--max-confirm` on the CLI exposes it
    without a code change for future tuning.

    `deadline_seconds` (belt-and-suspenders on top of `max_confirm`): a
    hard wall-clock budget for the WHOLE tick, checked before every retailer,
    store page and queued task -- so a tick still makes steady, bounded progress even if a future
    change re-enables more retailers or raises `max_confirm` without
    updating this default. `wall_clock` is injectable (defaults to
    `time.monotonic`) purely for deterministic tests.

    `clock` is the scheduling clock (due times, rate limiting). It defaults to
    the real time; passing `now` instead freezes it there, advanced only by
    the delays slept (offline fixture runs).
    """
    enabled = _enabled_retailers()
    if only is not None:
        by_slug = {r["slug"]: r for r in enabled}
        wanted = list(dict.fromkeys(only.split(",")))
        unknown = [slug for slug in wanted if slug not in by_slug]
        if unknown:
            raise UnknownOrDisabledStore(
                f"store {unknown[0]!r} is unknown or not enabled in config/retailers.yaml"
            )
        enabled = [by_slug[slug] for slug in wanted]
    # Looked up on `time` at call time (not bound as a default parameter
    # value) so `monkeypatch.setattr(cli_module.time, "sleep", ...)` in
    # tests -- the only way to intercept sleeping through `main()`, which
    # exposes no CLI flag for this -- actually takes effect. A default
    # bound at `def` time would capture the original `time.sleep` function
    # object once and ignore any later monkeypatch of the module attribute.
    sleep_fn = sleep_fn or time.sleep
    wall_clock = wall_clock or time.monotonic
    if clock is None:
        clock = (lambda: now) if now is not None else (lambda: datetime.now(timezone.utc))
    run_clock = RunClock(clock)
    started_at = now or run_clock.now()
    load_expiry_config()  # fail before any request if the age limits are unreadable
    injected_fetcher = fetcher is not None
    # Read before any request: a crawl with no contact address stops here. An
    # injected fixture or test fetcher sends nothing, so it needs none.
    user_agent = BOT_TOKEN if injected_fetcher else bot_user_agent()
    egress = EgressConfig(mode="DIRECT")

    # Mission item 4 defaults: a conservative per-retailer task cap (was an
    # unconfigurable 50 in fpt/scheduler/queue.py's own default) plus a
    # whole-tick wall-clock ceiling comfortably inside a 30-minute CI job.
    max_confirm = max_confirm if max_confirm is not None else 8
    deadline_seconds = deadline_seconds if deadline_seconds is not None else 1500.0  # 25 minutes
    tick_deadline_at = wall_clock() + deadline_seconds
    retailers_skipped_deadline: list[str] = []
    deadline_reached = False

    def _out_of_time() -> bool:
        nonlocal deadline_reached
        deadline_reached = deadline_reached or wall_clock() >= tick_deadline_at
        return deadline_reached

    summary: dict = {
        "started_at": started_at.isoformat(),
        "registered_adapters": registered_slugs(),
        "retailers": [],
    }

    task_id_counter = 1
    swept: dict[str, int] | None = None
    all_observations: list[dict] = []
    deal_actions: list[dict] = []
    persisted_count = 0

    def _crawl_store(conn, retailer_cfg: dict, robots_gate: RobotsGate):
        nonlocal task_id_counter, persisted_count

        slug = retailer_cfg["slug"]
        adapter_slug = retailer_cfg.get("adapter_slug", slug)
        base_url = retailer_cfg.get("base_url", "")
        allowed_hosts = retailer_cfg.get("allowed_hosts") or []
        retailer_summary: dict = {"slug": slug, "pages": []}

        if not allowed_hosts:
            # Security review M3: no allowlist configured means no URL
            # for this retailer can ever pass `check_url_safety` -- fail
            # loud rather than silently fetching an unvalidated URL.
            retailer_summary["error"] = "no_allowed_hosts_configured"
            return retailer_summary, None

        try:
            adapter = get_adapter(adapter_slug)
        except Exception as exc:  # noqa: BLE001
            retailer_summary["error"] = f"unregistered_adapter:{redact(str(exc))}"
            return retailer_summary, None

        # Security review M2: `--use-stealth` alone is never enough --
        # it must be combined with this retailer's own
        # `stealth_approved: true` (default false for every retailer).
        # An injected fetcher (tests, `--fixtures-manifest`) bypasses
        # this entirely since it never touches a real network client.
        if injected_fetcher:
            retailer_fetcher = fetcher
        else:
            retailer_stealth = use_stealth and bool(retailer_cfg.get("stealth_approved", False))
            retailer_fetcher = HttpFetcher(use_stealth=retailer_stealth)
        # Once the store answers 429 or 403 it is asked nothing more.
        retailer_fetcher = recorder = RefusalRecorder(retailer_fetcher)

        retailer_id = _resolve_retailer_id(conn, slug) if conn is not None else None
        if conn is not None and retailer_id is None:
            retailer_summary["warning"] = _NOT_SEEDED_WARNING

        policy_cfg = dict(retailer_cfg.get("policy", {}))
        crawl_delay = robots_gate.crawl_delay(
            retailer_slug=slug, base_url=base_url, fetcher=retailer_fetcher, egress=egress,
            user_agent=user_agent, timeout_s=30.0, allowed_hosts=allowed_hosts, resolver=resolver,
        )
        policy_cfg["min_delay_s"] = effective_min_delay_s(policy_cfg.get("min_delay_s", 10), crawl_delay)
        limiter = RetailerLimiter(_build_retailer_policy(policy_cfg))

        pages = _discovery_pages_for(slug, conn=conn, retailer_id=retailer_id, now=run_clock.now())
        if max_discovery_pages is not None:
            pages = pages[:max_discovery_pages]

        for page_cfg in pages:
            page_type = _page_type_for(page_cfg["page_type"])
            category = page_cfg.get("category_hint", "other")
            page_result: dict = {"url": page_cfg["url"], "page_type": page_type.value}

            url = page_cfg["url"]
            pages_fetched = 0
            page_max = max(1, int(page_cfg.get("max_pages", 1)))
            complete = False  # did this sweep reach the end of the listing?

            while recorder.refusal is None and url and pages_fetched < page_max:
                if _out_of_time():
                    page_result.setdefault("outcome", "SKIPPED_DEADLINE")
                    break
                pages_fetched += 1

                task = _FakeTask(task_id_counter, url, page_type)
                task_id_counter += 1
                request = adapter.build_request(task)
                robots = {
                    "retailer_slug": slug, "fetcher": retailer_fetcher, "egress": egress,
                    "user_agent": user_agent, "timeout_s": 30.0,
                    "allowed_hosts": allowed_hosts, "resolver": resolver,
                }
                # robots.txt judges what is really asked, and every redirect of it.
                robots_check = robots_gate.admits_url(request.url, **robots)
                if not robots_check.allowed:
                    page_result["outcome"] = "SKIPPED_ROBOTS"
                    page_result["robots_reason"] = robots_check.reason
                    break

                admitted, deny_reason = limiter.can_admit("DISCOVERY", now=run_clock.now())
                if not admitted:
                    page_result["outcome"] = "SKIPPED_BUDGET"
                    page_result["budget_reason"] = deny_reason
                    break

                try:
                    response = fetch_safely(
                        retailer_fetcher, request, egress, user_agent, timeout_s=30.0,
                        allowed_hosts=allowed_hosts, resolver=resolver,
                        may_fetch=lambda url: robots_gate.admits_url(url, **robots).allowed,
                    )
                except UnsafeUrlError as exc:
                    page_result["error"] = f"unsafe_url:{exc.reason}"
                    break
                except Exception as exc:  # noqa: BLE001
                    page_result["error"] = f"fetch_failed:{redact(str(exc))}"
                    break

                limiter.record_request(now=run_clock.now())

                sentinels = tuple(adapter.content_sentinels(page_type))
                block_check = detect_block_or_empty(
                    status=response.status,
                    body=response.body,
                    final_url=response.final_url,
                    request_url=request.url,
                    sentinels=sentinels,
                )
                limiter.record_outcome(blocked=block_check.outcome.value == "BLOCKED", now=run_clock.now())
                page_result["outcome"] = block_check.outcome.value
                page_result["block_signature"] = block_check.block_signature

                run_clock.sleep(limiter.next_delay_s(), sleep_fn)

                # BLOCKED/EMPTY/etc: never parsed, never persisted -- no
                # observation or deal is ever attempted from a non-OK fetch.
                if block_check.outcome.value != "OK":
                    break

                # Robustness review M4: a hostile/malformed page must
                # never crash the whole tick.
                try:
                    parse_result = adapter.parse(response)
                except RecursionError:
                    page_result["error"] = "recursion_limit_exceeded"
                    break
                except Exception as exc:  # noqa: BLE001
                    page_result["error"] = f"parse_failed:{redact(str(exc))}"
                    break

                page_result["parse_outcome"] = parse_result.outcome.value
                page_result["discovered_count"] = page_result.get("discovered_count", 0) + len(parse_result.discovered)
                page_result["listing_count"] = page_result.get("listing_count", 0) + len(parse_result.listings)
                page_result["warnings"] = list(parse_result.warnings)

                next_url = parse_result.next_page_url
                if next_url:
                    # Security review M3: pagination follows a URL the
                    # RETAILER supplied in its own response -- validate
                    # it exactly like any other outbound URL before
                    # ever building a request from it.
                    next_safety = check_url_safety(next_url, allowed_hosts=allowed_hosts, resolver=resolver)
                    if not next_safety.allowed:
                        page_result.setdefault("warnings", []).append(f"next_page_url_unsafe:{next_safety.reason}")
                        next_url = None

                # Committed per store page, so a killed run keeps it.
                with conn.transaction() if conn is not None else nullcontext():
                    page_persisted = persist_store_page(
                        conn, retailer_cfg=retailer_cfg, retailer_id=retailer_id, page_cfg=page_cfg,
                        url=url, page_type=page_type, category=category, parse_result=parse_result,
                        response=response, adapter=adapter, allowed_hosts=allowed_hosts,
                        resolver=resolver, page_result=page_result, should_stop=_out_of_time,
                    )
                persisted_count += page_persisted.persisted_count
                all_observations.extend(page_persisted.observations)
                deal_actions.extend(page_persisted.deal_actions)

                complete = not next_url and not page_result.get("stopped_early")
                url = next_url

            page_result["sweep"] = "complete" if complete else "partial"
            retailer_summary["pages"].append(page_result)

        # Drain this retailer's QUEUED ENROLL/CONFIRM/HOT/BASELINE
        # crawl_tasks within its rate-limit budget -- this is what
        # actually performs the product-page fetches the enroller (and
        # fpt/store/pipeline.py, on candidate detection) queued above,
        # in the SAME tick where doing so respects the confirmation gap
        # (a CONFIRM task's `not_before` is never before this tick's
        # `now`, so it is only ever leased on a LATER tick).
        if recorder.refusal is None and conn is not None and retailer_id is not None:
            drain_result = drain_retailer_queue(
                conn, retailer_id=retailer_id, retailer_slug=slug, base_url=base_url, adapter=adapter,
                fetcher=retailer_fetcher, egress=egress, limiter=limiter, robots_gate=robots_gate,
                allowed_hosts=allowed_hosts, user_agent=user_agent, timeout_s=30.0,
                now=run_clock.now(), resolver=resolver, sleep_fn=sleep_fn, max_tasks=max_confirm,
                clock=run_clock,
                # A refusal from any request ends the queue, another host's robots.txt included.
                should_stop=lambda: _out_of_time() or recorder.refusal is not None,
            )
            retailer_summary["queue"] = drain_result.tasks
            for task_result in drain_result.tasks:
                for ingested in task_result.get("ingested", []):
                    persisted_count += ingested["observations"]
                    for kind in ingested["deal_actions"]:
                        if kind != "none":
                            deal_actions.append(
                                {"retailer": slug, "kind": kind, "source": task_result["kind"]}
                            )

        return retailer_summary, recorder.refusal

    def _record_listing(conn, retailer_cfg: dict, *, status: str = "DONE", outcome: str | None) -> None:
        """A discovery row for a listing no stored row speaks for: BLOCKED or
        FAILED, so the export does not call the store up to date, or OK for a
        listing read with nothing on it."""
        if conn is None:
            return
        slug = retailer_cfg["slug"]
        with conn.transaction(), conn.cursor() as cur:
            retailer_id = _resolve_retailer_id(conn, slug)
            if retailer_id is not None:
                get_or_create_crawl_task(
                    cur, retailer_id=retailer_id, kind="DISCOVERY",
                    page_type=PageType.CLEARANCE_LISTING, url=retailer_cfg.get("base_url", ""),
                    dedupe_key=f"DISCOVERY:{slug}:result:{run_clock.now().isoformat()}",
                    status=status, outcome=outcome,
                )

    def _process_retailers(conn) -> None:
        retailers = enabled
        if conn is not None:
            retailers = _least_recently_swept_first(conn, retailers)
        shared_gate = RobotsGate()

        def crawl_one(retailer_cfg: dict, is_retry: bool):
            slug = retailer_cfg["slug"]
            try:
                # A retry reads robots.txt again: the refusal may have been for it.
                store_summary, refusal = _crawl_store(
                    conn, retailer_cfg, RobotsGate() if is_retry else shared_gate
                )
            except Exception as exc:  # noqa: BLE001 - one store must not stop the others
                logger.error("cli.store_crashed store=%s error=%s", slug, redact(str(exc)))
                _record_listing(conn, retailer_cfg, status="FAILED", outcome=None)
                return {"slug": slug, "pages": [], "error": f"crashed:{type(exc).__name__}",
                        "crashed": True}, None
            result = classify(store_summary, refusal)
            if result == "refused":
                _record_listing(conn, retailer_cfg, outcome="BLOCKED")
            elif result == "failed":
                _record_listing(conn, retailer_cfg, status="FAILED", outcome=None)
            elif result == "empty":
                _record_listing(conn, retailer_cfg, outcome="OK")
            return store_summary, refusal

        for store_summary in crawl_stores(
            retailers, crawl_one, clock=run_clock, sleep_fn=sleep_fn, gap_s=store_gap_seconds,
            out_of_time=_out_of_time, time_left=lambda: tick_deadline_at - wall_clock(),
            on_unasked_refusal=lambda cfg: _record_listing(conn, cfg, outcome="BLOCKED"),
        ):
            if store_summary.get("note") == "deadline":
                retailers_skipped_deadline.append(store_summary["slug"])
                logger.warning("cli.tick_deadline_exceeded skipping_retailer=%s", store_summary["slug"])
            else:
                summary["retailers"].append(store_summary)

    db_status: str
    try:
        with connect() as conn:
            enable_incremental_commits(conn)
            if not table_exists(conn, "price_observations"):
                db_status = "skipped: price_observations table does not exist yet"
                _process_retailers(None)
            else:
                _process_retailers(conn)
                if only is None:
                    swept = sweep_deals(conn, run_clock.now())
                db_status = f"connected: persisted {persisted_count} observation(s)"
    except DatabaseUnavailable as exc:
        db_status = f"dry-run (no DB): {exc}"
        _process_retailers(None)

    summary["results"] = results_by_name(summary["retailers"])
    summary["results"]["skipped"] += retailers_skipped_deadline
    summary["observations"] = all_observations
    summary["deal_actions"] = deal_actions
    summary["db"] = db_status
    summary["retailers_skipped_deadline"] = retailers_skipped_deadline
    summary["max_confirm"] = max_confirm
    summary["deadline_reached"] = deadline_reached
    summary["deals_swept"] = swept
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fpt", description="Fishing Gear Deal Tracker CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    tick_parser = subparsers.add_parser("tick", help="Run one scheduler tick")
    tick_parser.add_argument(
        "--only",
        default=None,
        metavar="SLUG",
        help="Crawl only these enabled stores (comma separated), one at a time, and skip the global "
             "deal sweep (run `export` afterwards, which sweeps). Exits 1 if a store is unknown or "
             "disabled, or the database or a retailer row is missing.",
    )
    tick_parser.add_argument(
        "--store-gap-seconds",
        type=float,
        default=0.0,
        help="Wait this long between one store and the next.",
    )
    tick_parser.add_argument(
        "--max-discovery-pages",
        type=int,
        default=None,
        help="Limit discovery pages fetched per retailer (smoke-test use)",
    )
    tick_parser.add_argument(
        "--use-stealth",
        action="store_true",
        help="Escalate to StealthyFetcher (never enabled by default; requires owner approval, see architecture doc 7.3/A4)",
    )
    tick_parser.add_argument(
        "--fixtures-manifest",
        default=None,
        help="Path to a JSON {url: file_path} manifest -- runs the tick with zero network access, "
             "serving fixture bytes instead (see fpt/fetch/fixture_fetcher.py). Never contacts a real retailer.",
    )
    tick_parser.add_argument(
        "--now",
        default=None,
        help="ISO-8601 timestamp to treat as 'now' for this tick (offline/testing use only -- "
             "lets --fixtures-manifest runs simulate the passage of time between ticks without sleeping).",
    )
    tick_parser.add_argument(
        "--max-confirm",
        type=int,
        default=None,
        help="Cap on QUEUED ENROLL/CONFIRM/HOT/BASELINE crawl_tasks drained PER RETAILER this tick "
             "(default 8; was an unconfigurable 50 -- see run_tick's docstring for why that made a real "
             "run drain only 15/248 queued tasks in 15 minutes). Raise this once throughput is proven safe.",
    )
    tick_parser.add_argument(
        "--deadline-seconds",
        type=float,
        default=None,
        help="Whole-tick wall-clock budget (default 1500s / 25min); once exceeded, remaining retailers "
             "are skipped outright and retried on the next tick, so a tick never runs past a CI job's "
             "own timeout regardless of how many retailers are enabled.",
    )
    tick_parser.add_argument(
        "--log-level",
        default="INFO",
        help="Log level for streamed queue/pipeline/enroller diagnostics (default INFO).",
    )

    export_parser = subparsers.add_parser(
        "export", help="Build and publish the public deals feed (architecture doc 3.4)"
    )
    export_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and validate the feed but do not write to storage",
    )
    export_parser.add_argument(
        "--force",
        action="store_true",
        help="Skip the integrity gate (dropped-deals check) and promote unconditionally",
    )

    subparsers.add_parser(
        "backfill-categories",
        help="Classify, hide clothing, fix names and add photos on stored rows (pause the crawl first)",
    )

    subparsers.add_parser(
        "private-deals",
        help="Turn owner-viewed captures into deals and write private/private-deals.json (never published)",
    )

    args = parser.parse_args(argv)
    _configure_logging(getattr(args, "log_level", "INFO"))

    if args.command == "tick":
        tick_now = datetime.fromisoformat(args.now) if args.now else None
        tick_fetcher = None
        if args.fixtures_manifest:
            tick_fetcher = build_fixture_fetcher(args.fixtures_manifest, now=tick_now or datetime.now(timezone.utc))
        try:
            summary = run_tick(
                max_discovery_pages=args.max_discovery_pages,
                use_stealth=args.use_stealth,
                fetcher=tick_fetcher,
                now=tick_now,
                max_confirm=args.max_confirm,
                deadline_seconds=args.deadline_seconds,
                only=args.only,
                store_gap_seconds=args.store_gap_seconds,
            )
        except UnknownOrDisabledStore as exc:
            logger.error("cli.unknown_or_disabled_store %s", exc)
            json.dump({"error": {"code": "UNKNOWN_OR_DISABLED_STORE", "message": str(exc), "details": {}}},
                      sys.stdout, indent=2)
            sys.stdout.write("\n")
            return 1
        except BotIdentityError as exc:
            logger.error("cli.no_bot_identity %s", exc)
            json.dump({"error": {"code": "BOT_IDENTITY_MISSING", "message": str(exc), "details": {}}},
                      sys.stdout, indent=2)
            sys.stdout.write("\n")
            return 1
        # A matrix leg that never reached the database stored nothing: go red.
        # So must a store with no `retailers` row, which persistence skips.
        failure: tuple[str, str] | None = None
        if args.only is not None:
            if not summary["db"].startswith("connected"):
                failure = ("DB_NOT_CONNECTED", "ran without a usable database")
            elif any(r.get("warning") == _NOT_SEEDED_WARNING for r in summary["retailers"]):
                failure = ("RETAILER_NOT_SEEDED", "has no row in the retailers table")
        crashed = [r["slug"] for r in summary["retailers"] if r.get("crashed")]
        if not failure and crashed:
            failure = ("STORE_FAILED", f"stopped with an error on: {', '.join(crashed)}")
        if failure:
            code, reason = failure
            message = (reason if code == "STORE_FAILED"
                       else f"store {args.only!r} {reason}, so nothing was saved")
            logger.error("cli.%s %s", code.lower(), message)
            summary["error"] = {"code": code, "message": message, "details": {}}
        json.dump(summary, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return 1 if failure else 0

    if args.command == "backfill-categories":
        try:
            with connect() as conn:
                enable_incremental_commits(conn)
                result = backfill(conn)
        except DatabaseUnavailable as exc:
            json.dump({"error": str(exc)}, sys.stdout, indent=2)  # code and type only
            sys.stdout.write("\n")
            return 1
        json.dump(asdict(result), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    if args.command == "private-deals":
        now = datetime.now(timezone.utc)
        try:
            with connect() as conn:
                result = process_pending_captures(conn)
                deals = fetch_private_deals(conn, now=now)
        except DatabaseUnavailable as exc:
            json.dump({"error": str(exc)}, sys.stdout, indent=2)  # code and type only
            sys.stdout.write("\n")
            return 1
        path = write_private_deals(deals, generated_at=now)
        json.dump(
            {
                "captures_processed": result.processed,
                "outcomes": result.outcomes,
                "errors": result.errors,
                "private_deals": len(deals),
                "file": str(path),
            },
            sys.stdout,
            indent=2,
        )
        sys.stdout.write("\n")
        return 1 if result.errors else 0

    if args.command == "export":
        try:
            with connect() as conn:
                if not args.dry_run:
                    sweep_deals(conn, datetime.now(timezone.utc))
                storage = build_storage_from_env()
                outcome = run_export(conn, storage, force=args.force, dry_run=args.dry_run)
        except DatabaseUnavailable as exc:
            json.dump({"error": str(exc)}, sys.stdout, indent=2)  # code and type only
            sys.stdout.write("\n")
            return 1

        json.dump(
            {
                "export_id": outcome.export_id,
                "promoted": outcome.promoted,
                "gate_failures": outcome.gate_failures,
                "counts": outcome.counts,
                "dropped": outcome.dropped,
                "files_written": outcome.files_written,
            },
            sys.stdout,
            indent=2,
            default=str,
        )
        sys.stdout.write("\n")
        return 0 if outcome.promoted or args.dry_run else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
