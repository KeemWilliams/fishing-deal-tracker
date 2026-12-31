"""Faults that need no database: the block check (fault 5), against synthetic
pages everywhere and against two real saved pages where they exist locally. Database faults are in tests/integration/test_fault_regressions_db.py
and the site link list (fault 2) is in site/src/lib/safe-url.config.test.ts."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from fpt.adapters._shared import is_blocked
from fpt.adapters.registry import get_adapter
from fpt.core.models import FetchRequest, FetchResponse, PageType, ResponseOutcome
from fpt.fetch.blocks import CHALLENGE_PAGE_MAX_BYTES, detect_block_or_empty

FIXTURES = Path(__file__).parent / "fixtures"
REAL = FIXTURES / "real_pages"
SWH_URL = "https://www.sportsmans.com/deals-clearance/fishing-clearance/c/cat101209"
ACADEMY_URL = "https://www.academy.com/c/academy-clearance"


def _judge(slug: str, page_type: PageType, url: str, body: bytes, status: int = 200):
    """What a run does with a fetched page: block check first, then the parser."""
    adapter = get_adapter(slug)
    check = detect_block_or_empty(status=status, body=body, final_url=url, request_url=url,
                                  sentinels=tuple(adapter.content_sentinels(page_type)))
    request = FetchRequest(task_id=1, page_type=page_type, url=url)
    parsed = adapter.parse(FetchResponse(
        request=request, status=status, final_url=url, headers={}, body=body, elapsed_ms=1,
        fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="saved"))
    return check, parsed


def _synthetic_store_page() -> bytes:
    """A full-size store page whose add-on settings mention a Turnstile
    captcha: the synthetic product grid, plus an invented script and filler."""
    grid = (FIXTURES / "sportsmans_warehouse" / "clearance_fishing.html").read_bytes()
    script = (b"<script>ACC.addons.captchaaddon.captchaEnabledForCurrentStore = true;"
              b"ACC.addons.captchaaddon.turnstileSiteKey = 'SYNTHETIC';</script>")
    filler = b"<!-- " + b"filler " * (CHALLENGE_PAGE_MAX_BYTES // 7) + b"-->"
    return grid.replace(b"</body>", script + filler + b"</body>")


def test_fault5_a_store_page_that_mentions_captcha_is_read():
    body = _synthetic_store_page()
    assert b"captcha" in body and len(body) > CHALLENGE_PAGE_MAX_BYTES

    check, parsed = _judge("sportsmans_warehouse", PageType.CATALOG_LISTING, SWH_URL, body)

    assert check.outcome == ResponseOutcome.OK, check.block_signature
    assert parsed.outcome == ResponseOutcome.OK, parsed.block_signature
    assert [i.retailer_product_code for i in parsed.discovered] == ["p38069", "p255459", "p273093"]


@pytest.mark.parametrize("status", [200, 403])
def test_fault5_guard_synthetic_academy_challenge_stays_blocked(status):
    check, parsed = _judge("academy", PageType.CLEARANCE_LISTING, ACADEMY_URL,
                           (FIXTURES / "academy" / "block_page.html").read_bytes(), status=status)
    assert check.outcome == ResponseOutcome.BLOCKED
    assert parsed.outcome == ResponseOutcome.BLOCKED
    assert parsed.discovered == ()


@pytest.mark.real_pages
def test_fault5_fixture_really_contains_the_word_that_trips_the_check():
    assert b"captcha" in (REAL / "sportsmans_warehouse_clearance.html").read_bytes().lower()


@pytest.mark.real_pages
def test_fault5_real_sportsmans_warehouse_page_is_read():
    check, parsed = _judge("sportsmans_warehouse", PageType.CATALOG_LISTING, SWH_URL,
                           (REAL / "sportsmans_warehouse_clearance.html").read_bytes())
    assert check.outcome == ResponseOutcome.OK, check.block_signature
    assert parsed.outcome == ResponseOutcome.OK, parsed.block_signature
    assert len(parsed.discovered) == 46
    assert parsed.next_page_url == f"{SWH_URL}?page=1"
    reel = next(i for i in parsed.discovered if i.retailer_product_code == "p311206")
    assert (reel.price_cents, reel.claimed_reference_cents, reel.price_is_range) == (1977, 3999, False)


# A challenge page can arrive with a 200, so status alone must not be the test.
@pytest.mark.real_pages
@pytest.mark.parametrize("status", [200, 403])
def test_fault5_guard_real_academy_challenge_stays_blocked(status):
    check, parsed = _judge("academy", PageType.CLEARANCE_LISTING, ACADEMY_URL,
                           (REAL / "academy_captcha_challenge.html").read_bytes(), status=status)
    assert check.outcome == ResponseOutcome.BLOCKED
    assert parsed.outcome == ResponseOutcome.BLOCKED
    assert parsed.discovered == ()


_FILLER = b"<li>rod</li>" * 10_000  # well past any challenge page's size


@pytest.mark.parametrize("body,blocked", [
    # A full page that only mentions bot tooling in its scripts is content.
    (b"<title>Clearance</title><script>x.captchaEnabled=1;_abck='edgesuite'</script>" + _FILLER, False),
    # A short page carrying a signature is a challenge, whatever its title.
    (b"<title>One moment</title><div id='px-captcha'></div>", True),
    # A block title counts at any size, with or without a signature word.
    (b"<title>Access to this page has been denied.</title>" + _FILLER, True),
    (b"<title>Just a moment...</title>" + _FILLER, True),
], ids=["full-page-mention", "short-challenge", "denied-title", "moment-title"])
def test_block_check_needs_a_challenge_page_not_just_a_word(body, blocked):
    check = detect_block_or_empty(status=200, body=body, final_url=SWH_URL,
                                  request_url=SWH_URL, sentinels=())
    assert (check.outcome == ResponseOutcome.BLOCKED) is blocked, check.block_signature
    assert (is_blocked(body) is not None) is blocked
