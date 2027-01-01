"""Order, spacing and refusals for the stores one tick crawls.

Stores are crawled one at a time. A store that answers 429 with a Retry-After
gets one more try after that wait, if the run has time for it. A refusal is
never worked around: same runner, same address, same identity.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable
from urllib.parse import urlsplit

from fpt.scheduler.run_clock import RunClock

logger = logging.getLogger(__name__)

RESULTS = ("ok", "empty", "refused", "failed", "skipped")
# A longer Retry-After, or one that cannot be read, means no retry.
MAX_RETRY_AFTER_S = 86_400
# Time a retried store needs after its wait.
RETRY_RESERVE_S = 180.0


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Seconds to wait, from a Retry-After header (a number or an HTTP date).
    The store writes it, so this never raises: None, meaning do not retry, for
    anything unreadable or over `MAX_RETRY_AFTER_S`."""
    try:
        text = (value or "").strip()
        if text.isascii() and text.isdigit():
            wait = float(text)  # a very long number becomes infinity
        else:
            when = parsedate_to_datetime(text)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            wait = max(0.0, (when - now).total_seconds())
    except Exception:  # noqa: BLE001 - any failure means no retry
        return None
    return wait if wait <= MAX_RETRY_AFTER_S else None


@dataclass(frozen=True)
class Refusal:
    status: int
    retry_after_s: float | None


class RefusalRecorder:
    """A fetcher that remembers a 403 or 429, whichever request drew it
    (robots.txt, a listing page or a queued product page)."""

    def __init__(self, fetcher):
        self._fetcher = fetcher
        self.refusal: Refusal | None = None

    def fetch(self, request, egress, user_agent, timeout_s):
        response = self._fetcher.fetch(request, egress, user_agent, timeout_s)
        if response.status in (403, 429):
            # Recorded first: nothing in the headers may undo the refusal.
            self.refusal = Refusal(response.status, None)
            if response.status == 429:
                headers = {str(k).lower(): v for k, v in (response.headers or {}).items()}
                wait = parse_retry_after(headers.get("retry-after"), datetime.now(timezone.utc))
                self.refusal = Refusal(response.status, wait)
        return response


# The one parse warning that shows a product tile was recognised and set aside.
_OTHER_BADGE = "skipped_non_clearance_badge:"


def _listing_was_read(page: dict) -> bool:
    """The listing page was fetched and understood, with or without deals on it.
    An EMPTY parse counts only when every tile was set aside for its badge and
    at least one badge was readable. No tiles, no badges at all or an unreadable
    price may be a redesigned page."""
    if page.get("outcome") != "OK":
        return False
    if page.get("parse_outcome") == "OK":
        return True
    warnings = page.get("warnings") or []
    return (
        page.get("parse_outcome") == "EMPTY"
        and all(w.startswith(_OTHER_BADGE) for w in warnings)
        and any(w != f"{_OTHER_BADGE}none" for w in warnings)
    )


def classify(summary: dict, refusal: Refusal | None) -> str:
    """One word for what a store gave this run."""
    pages = summary.get("pages") or []
    blocked = any("BLOCKED" in (p.get("outcome"), p.get("parse_outcome")) for p in pages)
    # A refusal after the listing was read (a product page) leaves the listing good.
    read = sum((p.get("discovered_count") or 0) + (p.get("listing_count") or 0) for p in pages)
    if blocked or (refusal is not None and not read):
        return "refused"
    # robots.txt keeping us out of the listing is the store's refusal; one that
    # cannot be read is a failure.
    reasons = [p.get("robots_reason") or "" for p in pages if p.get("outcome") == "SKIPPED_ROBOTS"]
    if not read and any(not reason.startswith("robots_txt_") for reason in reasons):
        return "refused"
    unreachable = any(reason.startswith("robots_txt_") for reason in reasons)
    if unreachable or summary.get("error") or any(p.get("error") for p in pages):
        return "failed"
    if read:
        return "ok"
    if any(_listing_was_read(p) for p in pages):
        return "empty"
    # A page that answered but was not the listing: missing, changed or an error page.
    if any(p.get("outcome") in ("OK", "EMPTY", "NOT_FOUND", "STRUCTURE_CHANGED") for p in pages):
        return "failed"
    return "skipped"


def results_by_name(summaries: list[dict]) -> dict[str, list[str]]:
    return {name: [s["slug"] for s in summaries if s.get("result") == name] for name in RESULTS}


def crawl_stores(
    stores: list[dict],
    crawl_one: Callable[[dict, bool], tuple[dict, Refusal | None]],
    *,
    clock: RunClock,
    sleep_fn: Callable[[float], None],
    gap_s: float,
    out_of_time: Callable[[], bool],
    time_left: Callable[[], float],
    on_unasked_refusal: Callable[[dict], None] = lambda cfg: None,
) -> list[dict]:
    """Calls `crawl_one(store, is_retry)` for each store and returns their
    summaries in the given order. `crawl_one` must not raise.

    A refusal covers the whole host: its other stores are not asked until its
    Retry-After has passed, or at all when it gave none.
    """
    summaries: dict[str, dict] = {}
    closed: dict[str, datetime | None] = {}  # host -> when it may be asked again
    later: list[tuple[datetime, int, dict]] = []
    asked = False

    def host_of(cfg: dict) -> str:
        return urlsplit(cfg.get("base_url", "")).hostname or cfg["slug"]

    def attempt(cfg: dict, is_retry: bool) -> tuple[dict, Refusal | None]:
        nonlocal asked
        if asked and gap_s > 0:
            clock.sleep(gap_s, sleep_fn)
        asked = True
        summary, refusal = crawl_one(cfg, is_retry)
        summary["result"] = classify(summary, refusal)
        if refusal is not None:
            wait = None if is_retry else refusal.retry_after_s
            closed[host_of(cfg)] = None if wait is None else clock.now() + timedelta(seconds=wait)
            logger.warning(
                "crawl.refused store=%s status=%s retry_after_s=%s retry=%s",
                cfg["slug"], refusal.status, refusal.retry_after_s, is_retry,
            )
        summaries[cfg["slug"]] = summary
        return summary, refusal

    def not_asked(cfg: dict) -> None:
        summaries[cfg["slug"]] = {
            "slug": cfg["slug"], "pages": [], "result": "refused", "note": "host_refused_not_asked",
        }
        on_unasked_refusal(cfg)

    for index, cfg in enumerate(stores):
        host = host_of(cfg)
        if out_of_time():
            summaries[cfg["slug"]] = {"slug": cfg["slug"], "pages": [], "result": "skipped",
                                      "note": "deadline"}
            continue
        if host in closed:
            ready = closed[host]
            if ready is None or clock.now() < ready:
                not_asked(cfg)
                if ready is not None:
                    later.append((ready, index, cfg))
                continue
        summary, refusal = attempt(cfg, False)
        # Only a store that gave nothing is tried again.
        if summary["result"] == "refused" and refusal is not None and refusal.retry_after_s is not None:
            later.append((closed[host], index, cfg))

    for ready, _, cfg in sorted(later, key=lambda item: item[:2]):
        host = host_of(cfg)
        if host in closed:
            if closed[host] is None:
                continue
            ready = max(ready, closed[host])
        wait = max(0.0, math.ceil((ready - clock.now()).total_seconds()))
        if wait + gap_s + RETRY_RESERVE_S > time_left():
            logger.warning("crawl.retry_skipped store=%s wait_s=%.0f reason=no_time", cfg["slug"], wait)
            continue
        if wait:
            clock.sleep(wait, sleep_fn)
        first = summaries[cfg["slug"]]
        summary, _refusal = attempt(cfg, True)
        summary["retried_after"] = first.get("note") or "429"

    return [summaries[cfg["slug"]] for cfg in stores]
