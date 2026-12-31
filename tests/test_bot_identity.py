"""The crawler sends an identified, honest request or none at all. The header
tests run the real HTTP stack against a server on 127.0.0.1."""

from __future__ import annotations

import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import fpt.cli as cli_module
from fpt.core.models import FetchRequest, PageType
from fpt.fetch import http_fetcher as http_fetcher_module
from fpt.fetch.fetcher import EgressConfig, FetchTransportError
from fpt.fetch.http_fetcher import (
    MAX_BODY_BYTES,
    MAX_SHOPIFY_LISTING_BYTES,
    HttpFetcher,
    max_body_bytes_for,
)
from fpt.fetch.identity import DEFAULT_BOT_URL, BotIdentityError, bot_user_agent

_UA = bot_user_agent({"FISHPRICEBOT_CONTACT": "bot-owner@example.com"})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests: list[dict[str, str]] = []
        self.payload = b"ok"
        self.gzipped = False

    def handle_error(self, request, client_address):
        pass  # the client hanging up on an over-cap body is expected


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append({k.lower(): v for k, v in self.headers.items()})
        body = gzip.compress(self.server.payload) if self.server.gzipped else self.server.payload
        self.send_response(200)
        if self.server.gzipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def server(monkeypatch):
    for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    srv = _Server()
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _get(server, tmp_path, path="/page"):
    request = FetchRequest(task_id=1, page_type=PageType.PRODUCT,
                           url=f"http://127.0.0.1:{server.server_address[1]}{path}")
    return HttpFetcher(snapshot_dir=tmp_path).fetch(request, EgressConfig(mode="DIRECT"), _UA, 10.0)


class TestOutboundHeaders:
    def test_only_honest_headers_are_sent(self, server, tmp_path):
        response = _get(server, tmp_path)

        assert response.status == 200
        assert response.body == b"ok"
        sent = server.requests[0]
        assert sent["user-agent"] == _UA
        assert "referer" not in sent
        assert set(sent) <= {"host", "user-agent", "accept", "accept-encoding"}, sent
        assert "google" not in json.dumps(sent).lower()


class TestDownloadCap:
    def test_only_shopify_listings_get_the_larger_cap(self):
        assert max_body_bytes_for("https://x.com/collections/sale/products.json?limit=250") == MAX_SHOPIFY_LISTING_BYTES
        assert max_body_bytes_for("https://x.com/products/rod.js") == MAX_BODY_BYTES
        assert max_body_bytes_for("https://x.com/page?f=/products.json") == MAX_BODY_BYTES

    @pytest.mark.parametrize("gzipped", [False, True])
    def test_an_oversized_download_is_aborted_and_not_retried(self, server, tmp_path, monkeypatch, gzipped):
        monkeypatch.setattr(http_fetcher_module, "MAX_BODY_BYTES", 1000)
        server.payload = b"x" * 2_000_000
        server.gzipped = gzipped  # the cap counts decompressed bytes

        with pytest.raises(FetchTransportError) as excinfo:
            _get(server, tmp_path)

        assert "MAX_BODY_BYTES" in str(excinfo.value)
        assert len(server.requests) == 1

    def test_a_shopify_listing_above_the_default_cap_arrives_whole(self, server, tmp_path):
        server.payload = b"x" * (MAX_BODY_BYTES + 1)

        response = _get(server, tmp_path, "/collections/sale/products.json")

        assert response.body == server.payload

    def test_a_transport_error_is_retried_a_bounded_number_of_times(self, monkeypatch, tmp_path):
        from scrapling.fetchers import Fetcher

        calls = []

        def _boom(*args, **kwargs):
            calls.append(1)
            raise ConnectionError("reset")

        monkeypatch.setattr(Fetcher, "get", _boom)
        monkeypatch.setattr(http_fetcher_module, "RETRY_DELAY_S", 0)
        request = FetchRequest(task_id=1, page_type=PageType.PRODUCT, url="https://x.com/p")

        with pytest.raises(FetchTransportError):
            HttpFetcher(snapshot_dir=tmp_path).fetch(request, EgressConfig(mode="DIRECT"), _UA, 1.0)
        assert len(calls) == http_fetcher_module.TRANSPORT_ATTEMPTS


class TestIdentity:
    def test_default_url_and_the_configured_contact(self):
        assert _UA == f"FishPriceBot/0.1 (+{DEFAULT_BOT_URL}; bot-owner@example.com)"

    def test_the_url_can_be_overridden(self):
        env = {"FISHPRICEBOT_CONTACT": "a@b.dev", "FISHPRICEBOT_URL": "https://bot.example.com/about"}
        assert bot_user_agent(env) == "FishPriceBot/0.1 (+https://bot.example.com/about; a@b.dev)"

    @pytest.mark.parametrize("contact", ["", "  ", "bot@PRODUCT_DOMAIN", "not-an-email", "a@b.dev\r\nX: 1"])
    def test_a_missing_or_unusable_contact_is_refused(self, contact):
        with pytest.raises(BotIdentityError, match="FISHPRICEBOT_CONTACT"):
            bot_user_agent({"FISHPRICEBOT_CONTACT": contact})

    def test_tick_exits_nonzero_without_a_contact_and_sends_nothing(self, monkeypatch, capsys):
        monkeypatch.delenv("FISHPRICEBOT_CONTACT", raising=False)

        def _never(**kwargs):
            raise AssertionError("no fetcher may be built without an identity")

        monkeypatch.setattr(cli_module, "HttpFetcher", _never)

        assert cli_module.main(["tick"]) == 1
        error = json.loads(capsys.readouterr().out)["error"]
        assert error["code"] == "BOT_IDENTITY_MISSING"
        assert "FISHPRICEBOT_CONTACT" in error["message"]
