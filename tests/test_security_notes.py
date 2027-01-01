"""Follow-ups from the security re-review."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fpt.adapters._shared import is_misleading_url, sanitize_image_url
from fpt.core.models import FetchRequest, PageType
from fpt.fetch import robots_rules
from fpt.fetch.http_fetcher import HttpFetcher
from fpt.fetch.robots import RobotsGate, check_admission
from fpt.fetch.url_safety import is_blocked_ip

BASE = "https://store.example"
UA = "FishPriceBot/0.1 (+https://example.com/bot; owner@example.com)"

DOTTED = [
    "/a/%2e%2e/private", "/a/%2E%2E/private", "/a/.%2e/private", "/a/%2E./private",
    "/a/%2e/../private", "/a/%2e%2E/%2e/private", "/%2e%2e/private", "/a;x/%2e%2e/private",
]


def check(robots: str, path: str):
    return check_admission(base_url=BASE, path=path, fetch_text=lambda _u: robots, identified_user_agent=UA)


@pytest.mark.parametrize("path", DOTTED)
def test_encoded_dot_segments_are_judged_as_sent(path):
    assert not check("User-agent: *\nDisallow: /private\n", path).allowed


@pytest.fixture()
def sent():
    """The request target a local server received through the real client."""
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.requestline.split(" ")[1])
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def send(path: str) -> str:
        url = f"http://127.0.0.1:{server.server_port}{path}"
        request = FetchRequest(task_id=1, page_type=PageType.PRODUCT, url=url)
        HttpFetcher()._do_fetch(request, {"User-Agent": UA}, None, 5.0)
        return seen[-1]

    yield send
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("path", DOTTED + [
    "/a/%252e%252e/private", "/a/%2e%2e%2fprivate", "/a%2f..%2fprivate", "//x/%2e%2e//private",
    "/a/%2e", "/%7e%41", "/a?", "/a/..?q=1",
])
def test_the_judged_path_is_the_one_the_client_sends(sent, path):
    assert robots_rules.normalise_path(path) == robots_rules.normalise_path(sent(path))
    # Nothing the client would still collapse is left in what is judged.
    assert "/../" not in robots_rules.normalise_path(path).split("?")[0] + "/"


def test_an_empty_query_keeps_its_question_mark(monkeypatch):
    gate = RobotsGate()
    seen = []
    monkeypatch.setattr(gate, "admits", lambda **kw: seen.append(kw["path"]))
    for url in (f"{BASE}/a?", f"{BASE}/a?#f", f"{BASE}/a#?", f"{BASE}/a"):
        gate.admits_url(url)
    assert seen == ["/a?", "/a?", "/a", "/a"]


def test_crawl_delay_does_not_end_a_user_agent_list():
    robots = "User-agent: GPTBot\nCrawl-delay: 5\nUser-agent: Other\nDisallow: /\n"
    assert check(robots, "/x").reason == "whole_site_disallowed_for_group:GPTBot"


@pytest.mark.parametrize("rule", ["*/", "**/", "/*/*$", "*/*", "/*$", "*$"])
def test_rules_matching_every_path_block_the_whole_site(rule):
    result = check(f"User-agent: ClaudeBot\nDisallow: {rule}\n", "/x/y/")
    expected = rule != "/*/*$"  # needs a second slash, so not every path
    assert (result.reason == "whole_site_disallowed_for_group:ClaudeBot") is expected


@pytest.mark.parametrize("rule", ["/x/", "*/x", "*/$", "/$", "*.json"])
def test_narrower_rules_are_not_a_whole_site_block(rule):
    assert check(f"User-agent: ClaudeBot\nDisallow: {rule}\n", "/page").allowed


def test_very_long_urls_are_refused():
    long_url = "https://www.pennfishing.com/products/" + "a" * 4096
    assert is_misleading_url(long_url)
    assert not is_misleading_url(long_url[:4096])
    assert sanitize_image_url(long_url, base_url=BASE, allowed_hosts=frozenset({"www.pennfishing.com"})) is None


@pytest.mark.parametrize("address", ["2002:7f00:1::1", "2002:a00:1::", "2002:808:808::1"])
def test_6to4_addresses_are_blocked(address):
    assert is_blocked_ip(address)


def test_the_migration_connect_has_a_timeout(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("migrate_under_test", Path("deploy/migrate.py").resolve())
    migrate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate)
    seen = {}

    def connect(url, **kwargs):
        seen.update(kwargs)
        raise OSError("stop")

    monkeypatch.setattr(migrate.psycopg, "connect", connect)
    monkeypatch.setenv(migrate.DATABASE_URL_ENV_VAR, "postgresql://fake@db.invalid/fake")
    assert migrate.main([]) == 1
    assert seen == {"connect_timeout": 10}
