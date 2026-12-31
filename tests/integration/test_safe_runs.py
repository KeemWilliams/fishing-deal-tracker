"""A killed or over-budget run keeps its earlier work, and tasks queued in a
run can be drained in that run. No network: every fetch is served in memory."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import fpt.cli as cli_module
from fpt.adapters.tackle_warehouse import TackleWarehouseAdapter
from fpt.core.models import FetchResponse

from tests.integration._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401

_HOST = "https://www.tacklewarehouse.com"
_PAGE_1 = f"{_HOST}/catpage-CLEARRODSPP.html"
_PAGE_2 = f"{_HOST}/catpage-SECOND.html"
_PRODUCT_1 = f"{_HOST}/One_Rod/descpage-ONE.html"
_PRODUCT_2 = f"{_HOST}/Two_Rod/descpage-TWO.html"
_PRODUCT_BODY = (
    Path(__file__).parent.parent / "fixtures" / "tackle_warehouse" / "product_rod_single_variant.html"
).read_bytes()


def _grid(*urls: str) -> bytes:
    """Rows with no was-price, so each one is enrolled for a product fetch."""
    cells = "".join(
        f'<div class="cattable-wrap-cell" data-code="CODE-{i}">'
        f'<a class="cattable-wrap-cell-info" href="{url}">'
        f'<h3 class="cattable-wrap-cell-info-name">Rod {i}</h3></a>'
        f'<div class="cattable-wrap-cell-info-price">$<span>1.00</span></div></div>'
        for i, url in enumerate(urls)
    )
    return f"<html><body>{cells}<!-- gtm_impression --></body></html>".encode()


class _Fetcher:
    def __init__(self, bodies, *, clock=None, kill_on=None, on_fetch=None):
        self.bodies = bodies
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.kill_on = kill_on
        self.on_fetch = on_fetch
        self.calls: list[str] = []

    def fetch(self, request, egress, user_agent, timeout_s):
        url = request.url
        if url == self.kill_on:
            raise KeyboardInterrupt("simulated kill")
        if not url.endswith("robots.txt"):
            self.calls.append(url)
            if self.on_fetch:
                self.on_fetch()
        body = b"User-agent: *\nDisallow:\n" if url.endswith("robots.txt") else self.bodies.get(url)
        fetched_at = self.clock()
        return FetchResponse(
            request=request, status=404 if body is None else 200, final_url=url, headers={},
            body=body or b"", elapsed_ms=1, fetched_at=fetched_at, egress_mode="DIRECT",
            snapshot_ref=f"mem:{url}:{fetched_at.isoformat()}",
        )


@pytest.fixture()
def one_store(monkeypatch):
    def configure(*page_urls, min_delay_s=0.001):
        monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [{
            "slug": "tackle_warehouse", "base_url": _HOST, "adapter_slug": "tackle_warehouse",
            "allowed_hosts": ["www.tacklewarehouse.com"],
            "policy": {"min_delay_s": min_delay_s, "jitter_s": 0,
                       "max_requests_per_hour": 9000, "max_requests_per_day": 9000},
            "tracked_url_cap": 2500,
        }])
        monkeypatch.setattr(cli_module, "_discovery_pages_for", lambda slug, **_: [
            {"page_type": "CLEARANCE_LISTING", "url": url, "category_hint": "rod",
             "interval_minutes": 240, "max_pages": 1}
            for url in page_urls
        ])
    return configure


def _scalar(conn, sql):
    return conn.execute(sql).fetchone()[0]


def test_kill_during_second_store_page_keeps_first_page(fresh_db, one_store):
    one_store(_PAGE_1, _PAGE_2)
    fetcher = _Fetcher({_PAGE_1: _grid(_PRODUCT_1)}, kill_on=_PAGE_2)

    with pytest.raises(KeyboardInterrupt):
        cli_module.run_tick(fetcher=fetcher, resolver=RESOLVER, sleep_fn=lambda s: None)

    assert _scalar(fresh_db, "SELECT count(*) FROM discovery_hits") == 1
    assert _scalar(fresh_db, "SELECT count(*) FROM crawl_tasks WHERE kind = 'ENROLL'") == 1


def test_kill_during_second_queue_task_keeps_first_task(fresh_db, one_store):
    one_store(_PAGE_1)
    fetcher = _Fetcher(
        {_PAGE_1: _grid(_PRODUCT_1, _PRODUCT_2), _PRODUCT_1: _PRODUCT_BODY}, kill_on=_PRODUCT_2
    )

    with pytest.raises(KeyboardInterrupt):
        cli_module.run_tick(fetcher=fetcher, resolver=RESOLVER, sleep_fn=time.sleep)

    statuses = dict(fresh_db.execute("SELECT url, status FROM crawl_tasks WHERE kind = 'ENROLL'").fetchall())
    assert statuses == {_PRODUCT_1: "DONE", _PRODUCT_2: "QUEUED"}
    assert _scalar(fresh_db, "SELECT count(*) FROM price_observations") >= 1


def test_task_queued_by_a_slow_fetch_is_drained_in_the_same_run(fresh_db, one_store):
    """Real clock: the store page takes longer to fetch than the polite delay."""
    one_store(_PAGE_1, min_delay_s=0.05)
    fetcher = _Fetcher(
        {_PAGE_1: _grid(_PRODUCT_1), _PRODUCT_1: _PRODUCT_BODY}, on_fetch=lambda: time.sleep(0.2)
    )

    cli_module.run_tick(fetcher=fetcher, resolver=RESOLVER)

    assert fetcher.calls == [_PAGE_1, _PRODUCT_1]


def test_injected_clock_drives_scheduling_and_keeps_full_delays(fresh_db, one_store):
    one_store(_PAGE_1, min_delay_s=10)
    now = [datetime(2026, 12, 1, tzinfo=timezone.utc)]
    sleeps: list[float] = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += timedelta(seconds=seconds)

    def slow_fetch():
        now[0] += timedelta(seconds=90)

    fetcher = _Fetcher(
        {_PAGE_1: _grid(_PRODUCT_1), _PRODUCT_1: _PRODUCT_BODY}, clock=lambda: now[0], on_fetch=slow_fetch
    )

    cli_module.run_tick(fetcher=fetcher, resolver=RESOLVER, sleep_fn=sleep, clock=lambda: now[0])

    assert fetcher.calls == [_PAGE_1, _PRODUCT_1]
    assert sleeps == [10, 10]


@pytest.mark.parametrize(
    "pages, expected_calls",
    [
        ((_PAGE_1, _PAGE_2), [_PAGE_1]),  # stops inside the page loop
        ((_PAGE_1,), [_PAGE_1]),          # stops before the queue drain
    ],
)
def test_time_budget_is_checked_between_pages(fresh_db, one_store, pages, expected_calls):
    one_store(*pages)
    elapsed = [0.0]
    fetcher = _Fetcher(
        {_PAGE_1: _grid(_PRODUCT_1), _PAGE_2: _grid(_PRODUCT_2)},
        on_fetch=lambda: elapsed.__setitem__(0, elapsed[0] + 100),
    )

    summary = cli_module.run_tick(
        fetcher=fetcher, resolver=RESOLVER, sleep_fn=lambda s: None,
        deadline_seconds=50, wall_clock=lambda: elapsed[0],
    )

    assert fetcher.calls == expected_calls
    assert summary["deadline_reached"] is True


def test_time_budget_is_checked_between_queue_tasks(fresh_db, one_store):
    one_store(_PAGE_1)
    elapsed = [0.0]
    fetcher = _Fetcher(
        {_PAGE_1: _grid(_PRODUCT_1, _PRODUCT_2), _PRODUCT_1: _PRODUCT_BODY},
        on_fetch=lambda: elapsed.__setitem__(0, elapsed[0] + 30),
    )

    summary = cli_module.run_tick(
        fetcher=fetcher, resolver=RESOLVER, sleep_fn=time.sleep,
        deadline_seconds=50, wall_clock=lambda: elapsed[0],
    )

    assert fetcher.calls == [_PAGE_1, _PRODUCT_1]
    assert summary["deadline_reached"] is True
    assert _scalar(fresh_db, "SELECT count(*) FROM crawl_tasks WHERE kind='ENROLL' AND status='QUEUED'") == 1


class _ExplodingAdapterError(Exception):
    pass


@pytest.mark.parametrize(
    "product_body, parse_error, expected",
    [
        (None, None, ("DONE", "NOT_FOUND")),
        (b"raises", None, ("FAILED", None)),
        (_PRODUCT_BODY, _ExplodingAdapterError, ("FAILED", "STRUCTURE_CHANGED")),
        (_PRODUCT_BODY, RecursionError, ("FAILED", "STRUCTURE_CHANGED")),
    ],
)
def test_failed_queue_task_is_recorded_and_the_run_goes_on(
    fresh_db, one_store, monkeypatch, product_body, parse_error, expected
):
    one_store(_PAGE_1)
    bodies = {_PAGE_1: _grid(_PRODUCT_1)}
    if product_body is not None:
        bodies[_PRODUCT_1] = product_body
    fetcher = _Fetcher(bodies)
    if product_body == b"raises":
        def fail():
            if fetcher.calls[-1] == _PRODUCT_1:
                raise ConnectionError("boom")
        fetcher.on_fetch = fail
    if parse_error is not None:
        # Patch the class: the registry may hand out one shared instance.
        real_parse = TackleWarehouseAdapter.parse

        def parse(self, response):
            if response.request.url == _PRODUCT_1:
                raise parse_error("bad page")
            return real_parse(self, response)

        monkeypatch.setattr(TackleWarehouseAdapter, "parse", parse)

    cli_module.run_tick(fetcher=fetcher, resolver=RESOLVER, sleep_fn=time.sleep)

    row = fresh_db.execute("SELECT status, outcome FROM crawl_tasks WHERE kind = 'ENROLL'").fetchone()
    assert row == expected
