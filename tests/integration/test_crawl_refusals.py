"""429 and 403 handling in a grouped tick, against a local HTTP server through
the real HttpFetcher, and a throwaway Postgres. No request leaves the machine."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

import fpt.cli as cli_module
import fpt.fetch.url_safety as url_safety_module
from fpt.core.models import FetchRequest
from fpt.export import runner
from fpt.fetch.http_fetcher import HttpFetcher

from ._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401
from ._shopify import listing_body, product, variant

OK_PAGE = (200, {}, listing_body([product(1, [variant(11, "40.00")])]))
ROBOTS = (200, {}, b"User-agent: *\nDisallow:\n")
PENN = "www.pennfishing.com"
BERKLEY = "www.berkley-fishing.com"
SHIMANO = "fishshop.shimano.com"


def refuse(retry_after: str | None = None, status: int = 429):
    return (status, {} if retry_after is None else {"Retry-After": retry_after}, b"Too Many Requests")


class Stores:
    """Answers by store host. Each host's listing responses are used in turn
    and the last one repeats."""

    def __init__(self):
        self.listing: dict[str, list] = {}
        self.robots: dict[str, tuple] = {}
        self.log: list[tuple[str, str]] = []  # (host, path)
        self.events: list[tuple] = []  # listing requests and sleeps, in order

    def answer(self, host: str, path: str):
        self.log.append((host, path))
        if path == "/robots.txt":
            return self.robots.get(host, ROBOTS)
        self.events.append(("request", host))
        queue = self.listing.get(host) or [OK_PAGE]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def listing_requests(self, host: str) -> int:
        return sum(1 for h, path in self.log if h == host and path != "/robots.txt")


@pytest.fixture()
def stores(monkeypatch):
    stores = Stores()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            parts = urlsplit(self.path)
            _, host, path = parts.path.split("/", 2)
            status, headers, body = stores.answer(host, f"/{path}")
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    real = HttpFetcher._do_fetch

    def local_only(self, request, headers, proxy_url, timeout_s):
        assert proxy_url is None
        parts = urlsplit(request.url)
        url = f"http://127.0.0.1:{server.server_port}/{parts.netloc}{parts.path}"
        local = FetchRequest(task_id=request.task_id, page_type=request.page_type, url=url)
        response = real(self, local, headers, proxy_url, timeout_s)
        response.url = request.url
        return response

    monkeypatch.setattr(HttpFetcher, "_do_fetch", local_only)
    monkeypatch.setattr(url_safety_module, "default_resolver", RESOLVER)
    monkeypatch.setenv("FISHPRICEBOT_CONTACT", "crawl-tests@example.com")
    try:
        yield stores
    finally:
        server.shutdown()
        server.server_close()


def run(stores, only: str, *, gap: float = 30.0, deadline: float = 2700.0) -> dict:
    sleeps = stores.events

    def sleep(seconds: float) -> None:
        sleeps.append(("sleep", seconds))

    return cli_module.run_tick(
        only=only, sleep_fn=sleep, resolver=RESOLVER, store_gap_seconds=gap,
        deadline_seconds=deadline,
    )


def slept_between(stores, first: int, second: int) -> float:
    """Seconds slept between the nth and mth listing request."""
    at = [i for i, e in enumerate(stores.events) if e[0] == "request"]
    return sum(e[1] for e in stores.events[at[first]:at[second]] if e[0] == "sleep")


def test_stores_in_a_group_are_spaced_out(fresh_db, stores):  # noqa: F811
    summary = run(stores, "penn,berkley")
    assert summary["results"]["ok"] == ["penn", "berkley"]
    assert slept_between(stores, 0, 1) >= 30 + 10  # the store's own delay, then the gap


def test_429_waits_for_retry_after_then_tries_once(fresh_db, stores):  # noqa: F811
    stores.listing[PENN] = [refuse("300"), OK_PAGE]
    summary = run(stores, "penn,berkley")
    assert stores.listing_requests(PENN) == 2
    assert summary["results"]["ok"] == ["penn", "berkley"]
    assert summary["results"]["refused"] == []
    assert [e for e in stores.events if e[0] == "request"] == [
        ("request", PENN), ("request", BERKLEY), ("request", PENN)]
    assert slept_between(stores, 0, 2) >= 300


def test_a_second_429_ends_it_and_other_stores_still_run(fresh_db, stores):  # noqa: F811
    stores.listing[PENN] = [refuse("5")]
    summary = run(stores, "penn,berkley")
    assert stores.listing_requests(PENN) == 2
    assert summary["results"]["refused"] == ["penn"]
    assert summary["results"]["ok"] == ["berkley"]


@pytest.mark.parametrize(
    "answer",
    [refuse(), refuse("3600"), refuse("soon"), refuse("1", status=403)],
    ids=["no-retry-after", "longer-than-the-run", "unreadable", "forbidden"],
)
def test_no_retry_without_a_usable_429_wait(fresh_db, stores, answer):  # noqa: F811
    stores.listing[PENN] = [answer]
    summary = run(stores, "penn,berkley", deadline=600)
    assert stores.listing_requests(PENN) == 1
    assert summary["results"]["refused"] == ["penn"]
    assert summary["results"]["ok"] == ["berkley"]


def test_a_refused_host_is_not_asked_for_its_other_brands(fresh_db, stores):  # noqa: F811
    stores.listing[SHIMANO] = [refuse()]
    summary = run(stores, "shimano,gloomis,penn")
    assert stores.listing_requests(SHIMANO) == 1
    assert summary["results"]["refused"] == ["shimano", "gloomis"]
    assert summary["results"]["ok"] == ["penn"]


def test_other_brands_on_a_host_wait_out_its_retry_after(fresh_db, stores):  # noqa: F811
    stores.listing[SHIMANO] = [refuse("200"), OK_PAGE]
    summary = run(stores, "shimano,gloomis,penn")
    assert summary["results"]["ok"] == ["shimano", "gloomis", "penn"]
    assert [e[1] for e in stores.events if e[0] == "request"] == [SHIMANO, PENN, SHIMANO, SHIMANO]
    assert slept_between(stores, 0, 2) >= 200


def test_a_refused_robots_txt_counts_as_refused(fresh_db, stores):  # noqa: F811
    stores.robots[PENN] = refuse()
    summary = run(stores, "penn,berkley")
    assert stores.listing_requests(PENN) == 0
    assert summary["results"]["refused"] == ["penn"]


def test_an_empty_listing_is_reported_as_empty(fresh_db, stores):  # noqa: F811
    stores.listing[PENN] = [(200, {}, listing_body([]))]
    assert run(stores, "penn")["results"]["empty"] == ["penn"]


def test_a_crash_in_one_store_does_not_stop_the_group(
    fresh_db, stores, monkeypatch, capsys  # noqa: F811
):
    real = cli_module.persist_store_page

    def persist(conn, **kwargs):
        if kwargs["retailer_cfg"]["slug"] == "penn":
            raise RuntimeError("boom")
        return real(conn, **kwargs)

    monkeypatch.setattr(cli_module, "persist_store_page", persist)
    monkeypatch.setattr(cli_module.time, "sleep", lambda s: None)
    assert cli_module.main(["tick", "--only", "penn,berkley"]) == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["results"]["failed"] == ["penn"]
    assert summary["results"]["ok"] == ["berkley"]
    assert summary["error"]["code"] == "STORE_FAILED"


def test_one_unknown_store_in_the_list_stops_before_any_request(
    fresh_db, stores, capsys  # noqa: F811
):
    assert cli_module.main(["tick", "--only", "penn,nosuchstore"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "UNKNOWN_OR_DISABLED_STORE"
    assert stores.log == []


def _meta_stale(conn, slug: str) -> bool:
    meta, _, _ = runner.build_export_documents(conn, generated_at=datetime.now(timezone.utc))
    return next(r for r in meta["retailers"] if r["slug"] == slug)["stale"]


def test_a_refused_listing_is_not_up_to_date_until_it_is_read_again(
    fresh_db, stores, monkeypatch  # noqa: F811
):
    run(stores, "penn")
    assert _meta_stale(fresh_db, "penn") is False
    # Due again: the next run is 12 hours later.
    fresh_db.execute("UPDATE discovery_pages SET last_swept_at = last_swept_at - interval '1 day'")
    stores.listing[PENN] = [refuse()]
    run(stores, "penn")
    assert _meta_stale(fresh_db, "penn") is True
    stores.listing[PENN] = [OK_PAGE]
    run(stores, "penn")
    assert _meta_stale(fresh_db, "penn") is False


def test_a_challenge_page_is_refused_and_not_up_to_date(fresh_db, stores):  # noqa: F811
    run(stores, "penn")
    fresh_db.execute("UPDATE discovery_pages SET last_swept_at = last_swept_at - interval '1 day'")
    stores.listing[PENN] = [(200, {}, b"<html><title>Access Denied</title>captcha</html>")]
    assert run(stores, "penn")["results"]["refused"] == ["penn"]
    assert _meta_stale(fresh_db, "penn") is True


def _due_again(conn) -> None:
    conn.execute("UPDATE discovery_pages SET last_swept_at = last_swept_at - interval '1 day'")


def _retailer(conn, slug: str) -> dict:
    meta, _, _ = runner.build_export_documents(conn, generated_at=datetime.now(timezone.utc))
    return next(r for r in meta["retailers"] if r["slug"] == slug)


@pytest.mark.parametrize(
    "answer",
    [(500, {}, b"oops"), (404, {}, b"gone"), (200, {}, b"<html>a redesigned page</html>")],
    ids=["server-error", "not-found", "changed-page"],
)
def test_a_failed_listing_is_not_up_to_date(fresh_db, stores, answer):  # noqa: F811
    run(stores, "penn")
    last_good = _retailer(fresh_db, "penn")["last_successful_fetch_at"]
    _due_again(fresh_db)
    stores.listing[PENN] = [answer]
    assert run(stores, "penn")["results"]["failed"] == ["penn"]
    row = _retailer(fresh_db, "penn")
    assert row["stale"] is True
    assert row["last_successful_fetch_at"] == last_good


def test_a_crashed_store_is_not_up_to_date(fresh_db, stores, monkeypatch):  # noqa: F811
    run(stores, "penn")
    _due_again(fresh_db)
    monkeypatch.setattr(cli_module, "persist_store_page", lambda *a, **k: 1 / 0)
    run(stores, "penn")
    assert _retailer(fresh_db, "penn")["stale"] is True


def test_a_listing_read_with_nothing_on_it_is_up_to_date(fresh_db, stores):  # noqa: F811
    stores.listing[PENN] = [(200, {}, listing_body([]))]
    run(stores, "penn")
    row = _retailer(fresh_db, "penn")
    assert row["stale"] is False
    assert row["last_successful_fetch_at"] is not None


@pytest.mark.parametrize(
    "retry_after",
    ["99999999999999999999", "9" * 400, "Fri, 31 Dec 9999 23:59:59 GMT",
     "Wed, 21 Oct 2026 07:28:00 +999999999999999999", "-5"],
    ids=["huge-number", "400-digits", "year-9999", "huge-offset", "negative"],
)
@pytest.mark.parametrize("refused_at", ["listing", "robots"])
def test_a_hostile_retry_after_ends_requests_to_that_store(
    fresh_db, stores, retry_after, refused_at  # noqa: F811
):
    if refused_at == "listing":
        stores.listing[SHIMANO] = [refuse(retry_after), OK_PAGE]
    else:
        stores.robots[SHIMANO] = refuse(retry_after)
    summary = run(stores, "shimano,gloomis,penn")
    asked = [path for host, path in stores.log if host == SHIMANO]
    assert asked == (["/robots.txt", asked[-1]] if refused_at == "listing" else ["/robots.txt"])
    assert summary["results"]["refused"] == ["shimano", "gloomis"]
    assert summary["results"]["ok"] == ["penn"]
