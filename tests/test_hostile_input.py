"""Values a store controls: Retry-After headers and product URLs."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fpt import crawl_order
from fpt.adapters._shared import sanitize_image_url, sanitize_offer_url
from fpt.export import validate
from fpt.fetch.url_safety import check_url_safety

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)

HOSTILE_RETRY_AFTER = {
    "huge-number": "99999999999999999999",
    "400-digits": "9" * 400,
    "5000-digits": "9" * 5000,
    "year-9999": "Fri, 31 Dec 9999 23:59:59 GMT",
    "huge-offset": "Wed, 21 Oct 2026 07:28:00 +999999999999999999",
    "edge-offset": "Fri, 31 Dec 9999 23:59:59 -2359",
    "negative": "-5",
    "over-a-day": "86401",
    "nan": "nan",
    "infinity": "inf",
    "junk": "soon",
    "huge-year": "Wed, 21 Oct 99999999999999999999 07:28:00 GMT",
}


@pytest.mark.parametrize("value", HOSTILE_RETRY_AFTER.values(), ids=HOSTILE_RETRY_AFTER)
def test_a_hostile_retry_after_means_no_retry(value):
    assert crawl_order.parse_retry_after(value, NOW) is None


def test_a_day_is_the_longest_wait():
    assert crawl_order.parse_retry_after("86400", NOW) == 86400


def test_the_refusal_is_recorded_before_the_header_is_read(monkeypatch):
    class Refused:
        status = 429
        headers = {"Retry-After": "5"}

    class Fetcher:
        def fetch(self, *args):
            return Refused()

    def broken(value, now):
        raise RuntimeError("parser")

    monkeypatch.setattr(crawl_order, "parse_retry_after", broken)
    recorder = crawl_order.RefusalRecorder(Fetcher())
    with pytest.raises(RuntimeError):
        recorder.fetch(None, None, "ua", 1)
    assert recorder.refusal == crawl_order.Refusal(429, None)


GOOD_URLS = [
    "https://www.pennfishing.com/products/battle-iii?variant=123",
    "https://www.pennfishing.com/collections/sale/products/rod-7-0%22?variant=1&x=a%20b",
    "https://www.pennfishing.com/products/caf\u00e9-reel",
    "https://www.pennfishing.com/products/a@b",
]
BAD_URLS = {
    "backslash-host": "https://evil.example\\@www.pennfishing.com/x",
    "backslash-path": "https://www.pennfishing.com\\evil.example/x",
    "newline": "https://www.pennfishing.com/x\ny",
    "tab-in-host": "https://www.penn\tfishing.com/x",
    "nul": "https://www.pennfishing.com/x\x00",
    "del": "https://www.pennfishing.com/x\x7f",
    "c1-control": "https://www.pennfishing.com/x\x85",
    "user": "https://user@www.pennfishing.com/x",
    "password": "https://user:pw@www.pennfishing.com/x",
    "empty-user": "https://@www.pennfishing.com/x",
    "port": "https://www.pennfishing.com:8443/x",
    "default-port": "https://www.pennfishing.com:443/x",
    "bad-port": "https://www.pennfishing.com:abc/x",
}
HOSTS = frozenset({"www.pennfishing.com"})


def _verdicts(url: str) -> dict:
    return {
        "offer": sanitize_offer_url(url, allowed_hosts=HOSTS) is not None,
        "fetch": check_url_safety(url, allowed_hosts=HOSTS, resolver=lambda h: ["93.184.216.34"]).allowed,
        "export": validate._url_error("penn", url, context="x") is None,
    }


@pytest.mark.parametrize("url", GOOD_URLS, ids=["variant", "encoded", "unicode", "at-in-path"])
def test_ordinary_store_urls_pass(url):
    assert _verdicts(url) == {"offer": True, "fetch": True, "export": True}


@pytest.mark.parametrize("url", BAD_URLS.values(), ids=BAD_URLS)
def test_a_misleading_url_is_refused_everywhere(url):
    assert _verdicts(url) == {"offer": False, "fetch": False, "export": False}


def test_image_urls_follow_the_same_rule():
    bad = "https://www.pennfishing.com/a\\b.jpg"
    assert sanitize_image_url(bad, base_url="", allowed_hosts=HOSTS) is None
