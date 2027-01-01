"""RFC 9309 robots.txt rules, through `check_admission`. All files are made up."""

from __future__ import annotations

import time

import pytest

from fpt.crawl_order import classify
from fpt.fetch.robots import check_admission, crawl_delay_seconds
from fpt.fetch.url_safety import UnsafeUrlError, fetch_safely

BASE = "https://store.example"
UA = "FishPriceBot/0.1 (+https://example.com/bot; owner@example.com)"


def allowed(robots: str, path: str) -> bool:
    return check_admission(
        base_url=BASE, path=path, fetch_text=lambda _url: robots, identified_user_agent=UA
    ).allowed


def star(*rules: str) -> str:
    return "User-agent: *\n" + "\n".join(rules) + "\n"


@pytest.mark.parametrize(
    "rules, path, expected",
    [
        (["Disallow: /collections/*sort_by*"], "/collections/sale?sort_by=price", False),
        (["Disallow: /*?page="], "/sale?page=2", False),
        (["Disallow: /*?page="], "/sale", True),
        (["Disallow: /*.json$"], "/collections/sale/products.json", False),
        (["Disallow: /*.json$"], "/collections/sale/products.json?limit=250", True),
        (["Allow: /", "Disallow: /private/"], "/private/x", False),
        (["Disallow: /c/", "Allow: /c/sale"], "/c/sale", True),
        (["Disallow: /c/", "Allow: /c/sale"], "/c/other", False),
        (["Disallow: /page", "Allow: /page"], "/page", True),
        (["Disallow: /a$"], "/a", False),
        (["Disallow: /a$"], "/ab", True),
        (["Disallow: /a$b"], "/a$b", False),
        (["Disallow: /*a*b*c"], "/xxaxxbxxc", False),
        (["Disallow: /*a*b*c"], "/xxcxxbxxa", True),
        (["Disallow: /ab*b$"], "/ab", True),
        (["Disallow: private"], "/private", False),
        (["Disallow:"], "/anything", True),
        (["Disallow: /Sale"], "/sale", True),
        (["disALLOW: /x"], "/x", False),
        (["Disallow: /caf%c3%a9"], "/caf\u00e9", False),
        (["Disallow: /caf\u00e9"], "/caf%C3%A9", False),
        (["Disallow: /%7Euser"], "/~user", False),
        (["Disallow: /a%2fb"], "/a%2Fb", False),
        (["Disallow: /a%2fb"], "/a/b", True),
        (["Disallow: /a%2Ab"], "/a*b", False),
        (["Disallow: /private"], "/x/../private", False),
        (["Disallow: /a b"], "/a%20b", False),
        (["Disallow: /x # comment"], "/x", False),
    ],
)
def test_rules(rules, path, expected):
    assert allowed(star(*rules), path) is expected


def test_stacked_user_agents_share_their_rules():
    robots = "User-agent: GPTBot\nSitemap: x\nUser-agent: OtherBot\n\nDisallow: /\n"
    check = check_admission(base_url=BASE, path="/x", fetch_text=lambda _u: robots, identified_user_agent=UA)
    assert check.reason == "whole_site_disallowed_for_group:GPTBot"


@pytest.mark.parametrize("line", ["Disallow: /", "Disallow: /*", "Disallow: *", "Disallow: /**"])
@pytest.mark.parametrize("agent", ["ClaudeBot", "claudebot", "*"])
def test_a_named_agent_blocked_everywhere_blocks_us(agent, line):
    assert not allowed(f"User-agent: {agent}\n{line}\nAllow: /collections/\n", "/collections/sale")


def test_repeated_groups_are_merged():
    robots = "User-agent: *\nDisallow: /a\n\nUser-agent: Other\nDisallow: /\n\nUser-agent: *\nDisallow: /b\n"
    assert [allowed(robots, p) for p in ("/a", "/b", "/c")] == [False, False, True]


def test_our_own_group_and_the_star_group_must_both_allow():
    robots = "User-agent: fishpricebot\nDisallow: /mine\n\nUser-agent: *\nDisallow: /all\n"
    assert [allowed(robots, p) for p in ("/mine", "/all", "/c")] == [False, False, True]


def test_another_agents_group_is_not_ours():
    assert allowed("User-agent: Fish\nDisallow: /a\nUser-agent: AhrefsBot\nDisallow: /\n", "/a")


@pytest.mark.parametrize(
    "robots, delay",
    [
        ("User-agent: *\nCrawl-delay: 5\n", 5),
        ("User-agent: a\nUser-agent: FishPriceBot\nCrawl-delay: 7\n\nUser-agent: *\nCrawl-delay: 5\n", 7),
        ("User-agent: a\nUser-agent: *\nCrawl-delay: 2.5\n", 2.5),
        ("User-agent: FishPriceBot\nDisallow: /x\nUser-agent: *\nCrawl-delay: 5\n", 5),
        ("User-agent: *\nCrawl-delay: 5\nUser-agent: GPTBot\nCrawl-delay: 50\n", 50),
        ("User-agent: *\nCrawl-delay: soon\n", None),
        ("User-agent: *\nCrawl-delay: -1\n", None),
        ("User-agent: *\nCrawl-delay: nan\n", None),
        ("User-agent: other\nCrawl-delay: 9\n", None),
    ],
)
def test_crawl_delay_comes_from_our_group(robots, delay):
    assert crawl_delay_seconds(robots, UA) == delay


@pytest.mark.parametrize("value", ["601", "9" * 400, "inf"])
def test_a_crawl_delay_we_cannot_honour_means_no_crawl(value):
    assert not allowed(f"User-agent: *\nCrawl-delay: {value}\n", "/x")


def test_an_oversized_file_is_not_admitted():
    assert not allowed(star("Disallow:") + "#" * 512_000, "/x")


def test_hostile_patterns_are_quick():
    robots = star(*["Disallow: /" + "*a" * 60 + "*b$"] * 300, "Disallow: /" + "a" * 100_000)
    started = time.perf_counter()
    assert allowed(robots, "/" + "a" * 4000)
    assert time.perf_counter() - started < 2


def test_robots_txt_itself_is_always_allowed():
    assert allowed(star("Disallow: /r"), "/robots.txt")


def test_a_listing_robots_disallows_is_reported_as_refused():
    summary = {"pages": [{"outcome": "SKIPPED_ROBOTS", "robots_reason": "disallowed_for_ua:*"}]}
    assert classify(summary, None) == "refused"
    for reason in ("robots_txt_unreachable", "robots_txt_too_large"):
        summary = {"pages": [{"outcome": "SKIPPED_ROBOTS", "robots_reason": reason}]}
        assert classify(summary, None) == "failed"


class _Redirects:
    def __init__(self, hops: dict):
        self.hops, self.asked = hops, []

    def fetch(self, request, egress, user_agent, timeout_s):
        from datetime import datetime, timezone

        from fpt.core.models import FetchResponse

        self.asked.append(request.url)
        location = self.hops.get(request.url)
        return FetchResponse(
            request=request, status=301 if location else 200, final_url=request.url,
            headers={"Location": location} if location else {}, body=b"ok", elapsed_ms=1,
            fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="r",
        )


def _follow(hops: dict, may_fetch=None):
    from fpt.core.models import FetchRequest, PageType
    from fpt.fetch.fetcher import EgressConfig

    fetcher = _Redirects(hops)
    request = FetchRequest(task_id=1, page_type=PageType.PRODUCT, url=f"{BASE}/a")
    try:
        response = fetch_safely(
            fetcher, request, EgressConfig(mode="DIRECT"), UA, 1.0, allowed_hosts=["store.example"],
            resolver=lambda h: ["93.184.216.34"], may_fetch=may_fetch,
        )
    except UnsafeUrlError as exc:
        return fetcher.asked, exc.reason
    return fetcher.asked, (response.request.url, response.final_url, response.status)


def test_a_redirect_is_followed_and_keeps_the_original_request():
    asked, result = _follow({f"{BASE}/a": "/b"})
    assert asked == [f"{BASE}/a", f"{BASE}/b"]
    assert result == (f"{BASE}/a", f"{BASE}/b", 200)


@pytest.mark.parametrize(
    "location, reason",
    [("https://elsewhere.example/x", "host_not_allowlisted:elsewhere.example"),
     ("/private", "redirect_disallowed_by_robots")],
)
def test_a_redirect_target_is_checked_before_it_is_requested(location, reason):
    asked, result = _follow({f"{BASE}/a": location}, may_fetch=lambda url: "private" not in url)
    assert asked == [f"{BASE}/a"]
    assert result == reason


def test_redirects_stop_after_five():
    asked, result = _follow({f"{BASE}/a": "/a"})
    assert len(asked) == 6 and result == "too_many_redirects"


def test_the_http_client_does_not_follow_redirects_itself(monkeypatch):
    from scrapling.fetchers import Fetcher

    from fpt.core.models import FetchRequest, PageType
    from fpt.fetch.http_fetcher import HttpFetcher

    seen = {}

    def get(url, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop")

    monkeypatch.setattr(Fetcher, "get", get)
    request = FetchRequest(task_id=1, page_type=PageType.PRODUCT, url=f"{BASE}/a")
    with pytest.raises(RuntimeError):
        HttpFetcher()._do_fetch(request, {"User-Agent": UA}, None, 1.0)
    assert seen["follow_redirects"] is False


# Made-up files with the rule shapes the enabled stores use (a Shopify
# storefront and a Hybris one), and the URL shapes the crawler builds for them.
SHOPIFY_LIKE = star(
    "Allow: /collections/account",
    "Disallow: /cart.js",
    "Disallow: /cdn/wpm/*.js",
    "Disallow: /collections/*sort_by*",
    "Disallow: /collections/*+*",
    "Disallow: /collections/*%2B*",
    "Disallow: */collections/*filter*&*filter*",
    "Disallow: /*?*oseid=*",
    "Disallow: /*?*ls=*&ls=*",
    "Disallow: /*?*preview_theme_id=*",
) + "\nUser-agent: Nutch\nDisallow: /\n"
HYBRIS_LIKE = star("Allow: /search*relevance&page*pageSize=20", "Disallow: /cart", "Disallow: /store-pickup/*/ffl")


@pytest.mark.parametrize(
    "robots, path, expected",
    [
        (SHOPIFY_LIKE, "/collections/sale/products.json?limit=250", True),
        (SHOPIFY_LIKE, "/collections/sale/products.json?limit=250&page=2", True),
        (SHOPIFY_LIKE, "/products/spinning-reel.js", True),
        (SHOPIFY_LIKE, "/collections/sale?sort_by=price", False),
        (SHOPIFY_LIKE, "/collections/rods+reels", False),
        (SHOPIFY_LIKE, "/collections/rods%2breels", False),
        (SHOPIFY_LIKE, "/en/collections/all?filter.a=1&filter.b=2", False),
        (SHOPIFY_LIKE, "/cart.js", False),
        (HYBRIS_LIKE, "/deals/fishing/c/cat1?pageSize=100", True),
        (HYBRIS_LIKE, "/deals/fishing/c/cat1?page=64", True),
        (HYBRIS_LIKE, "/gear/reels/some-reel/p/p123", True),
        (HYBRIS_LIKE, "/cart", False),
    ],
)
def test_store_shaped_files(robots, path, expected):
    assert allowed(robots, path) is expected
