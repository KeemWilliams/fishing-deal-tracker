"""Private lane: deal rules, URL checks, and what keeps it off the public site."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from fpt.capture.validate import validate_capture_payload
from fpt.deals.detect import load_deal_rules
from fpt.pipeline.validate import load_category_bands
from fpt.private_lane.output import PRIVATE_DIR
from fpt.private_lane.rules import Capture, NotADeal, evaluate, read_card
from fpt.private_lane.stores import safe_url

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
URL = "https://www.tacklewarehouse.com/Daiwa_Rod/descpage-DR.html"


def _capture(**overrides) -> Capture:
    raw = {"source": "listing_capture", "store_slug": "tackle_warehouse", "was_price_label": "msrp"}
    raw.update(overrides.pop("raw", {}))
    fields = dict(
        id=1, host="www.tacklewarehouse.com", product_url=URL, title="Daiwa Tatula Casting Rod",
        variant_label=None, condition="NEW", currency="USD", price_cents=4000,
        was_price_cents=10000, captured_at=NOW, raw=raw,
    )
    fields.update(overrides)
    return Capture(**fields)


def _evaluate(capture: Capture, held_since=None):
    return evaluate(
        capture, read_card(capture), held_since=held_since, rules=load_deal_rules(),
        bands=load_category_bands(), held_limit_hours=48,
    )


def _reason(capture: Capture) -> str:
    with pytest.raises(NotADeal) as caught:
        _evaluate(capture)
    return caught.value.reason


def test_qualifying_card():
    card = read_card(_capture())
    assert (card.category, card.claimed_kind, card.store_slug) == ("rod", "MSRP", "tackle_warehouse")
    verdict = _evaluate(_capture())
    assert (verdict.status, verdict.discount_pct) == ("ACTIVE", 60.0)


@pytest.mark.parametrize(
    "price,was,title,expected",
    [
        (7001, 10000, "Daiwa Casting Rod", "below_deal_threshold"),  # 29.99%
        (901, 1900, "Daiwa Casting Rod", "below_deal_threshold"),  # saves $9.99 on a rod
        (400, 600, "Daiwa Casting Rod", "out_of_band"),  # under the $5 rod floor
        (4000, 10000, "Daiwa Logo T-Shirt", "apparel"),
    ],
)
def test_not_a_deal(price, was, title, expected):
    assert _reason(_capture(price_cents=price, was_price_cents=was, title=title)) == expected


def test_category_minimum_saving_applies():
    # $2.50 off is enough for a hard bait, not for a rod.
    bait = _capture(price_cents=250, was_price_cents=500, title="Strike King Squarebill Crankbait")
    assert _evaluate(bait).status == "ACTIVE"
    assert _reason(_capture(price_cents=750, was_price_cents=1500)) == "below_deal_threshold"


def test_used_and_missing_was_price():
    assert _reason(_capture(condition="USED_UNGRADED")) == "not_new"
    assert _reason(_capture(was_price_cents=None)) == "no_claimed_reference"


def test_96_percent_is_rejected():
    verdict = _evaluate(_capture(price_cents=800, was_price_cents=20000))  # 96%
    assert (verdict.status, verdict.reason) == ("REJECTED", "implausible_discount")


def test_90_percent_waits_for_a_second_sighting():
    deep = _capture(price_cents=1000)
    assert _evaluate(deep).status == "HELD"
    assert _evaluate(deep, held_since=NOW - timedelta(hours=1)).status == "HELD"
    assert _evaluate(deep, held_since=NOW - timedelta(hours=7)).status == "ACTIVE"
    assert _evaluate(deep, held_since=NOW - timedelta(hours=49)).status == "HELD"


@pytest.mark.parametrize(
    "url",
    [
        "http://img.tacklewarehouse.com/a.jpg",
        "https://evil.example/a.jpg",
        "https://tacklewarehouse.com.evil.example/a.jpg",
        "https://eviltacklewarehouse.com/a.jpg",
        "https://tacklewarehouse.com@evil.example/a.jpg",
        "https://evil.example\\@tacklewarehouse.com/a.jpg",
        "https://img.tacklewarehouse.com:8443/a.jpg",
        "https://img.tacklewarehouse.com:abc/a.jpg",
        "javascript:alert(1)",
    ],
)
def test_unsafe_urls_are_dropped(url):
    assert safe_url(url, "tacklewarehouse.com") is None
    card = read_card(_capture(raw={"image_url": url, "listing_url": url}))
    assert card.image_url is None and card.listing_url is None


def test_server_validation_drops_mismatched_hosts_before_storing():
    capture = validate_capture_payload(
        {
            "product_url": URL,
            "title_raw": "Daiwa Rod",
            "current_price_cents": 4000,
            "raw": {
                "source": "listing_capture",
                "image_url": "https://evil.example/a.jpg",
                "listing_url": "https://www.academy.com/c/clearance",
            },
        }
    )
    assert capture.raw == {"source": "listing_capture"}


def test_server_validation_keeps_the_stores_own_image_host():
    image = "https://img.tacklewarehouse.com/DOM1.jpg"
    capture = validate_capture_payload(
        {"product_url": URL, "title_raw": "x", "current_price_cents": 1, "raw": {"image_url": image}}
    )
    assert capture.raw["image_url"] == image


@pytest.mark.parametrize(
    "overrides",
    [
        {"host": "evil.example", "product_url": "https://evil.example/p"},
        {"raw": {"store_slug": "academy"}},
    ],
)
def test_capture_not_from_its_store_is_refused(overrides):
    with pytest.raises(NotADeal):
        read_card(_capture(**overrides))


def test_private_directory_is_outside_the_site_and_gitignored():
    assert PRIVATE_DIR == ROOT / "private"
    assert "/private/" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_no_workflow_touches_the_private_output():
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "private" not in workflow.read_text(encoding="utf-8").lower(), workflow.name


def test_public_export_never_reads_captures_or_private_deals():
    for module in (ROOT / "fpt" / "export").glob("*.py"):
        source = module.read_text(encoding="utf-8").lower()
        for name in ("private_deals", "private_lane", "page_captures"):
            assert name not in source, module.name
