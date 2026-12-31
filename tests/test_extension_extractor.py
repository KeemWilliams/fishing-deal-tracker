"""Smoke test for the browser extension's pure extraction function
(extension/lib/extractor.js), run against hand-written HTML fixtures via
Node -- no browser, no DOM library, no live requests to any retailer.

Skips (does not fail) when `node` isn't on PATH, matching the project's
"never fail the suite over an optional tool" convention (see
tests/integration/conftest.py's DATABASE_URL skip).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "_browser_capture"
DRIVER = FIXTURES_DIR / "run_extractor.js"
ACADEMY_FIXTURE = Path(__file__).parent / "fixtures" / "academy" / "product_single_variant_instoreonly.html"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _run_extractor(html_file: Path, page_url: str = "", was_price_regex_source: str | None = None) -> dict | None:
    args = ["node", str(DRIVER), str(html_file), page_url]
    if was_price_regex_source:
        args.append(was_price_regex_source)
    result = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, f"node driver failed: {result.stderr}"
    return json.loads(result.stdout)


def test_scheels_fixture_extracts_current_and_was_price():
    """Scheels hand-written fixture: JSON-LD gives current price + title +
    condition; the site-specific wasPriceRegex (mirrored here, since the
    driver takes it as an arg rather than requiring site-configs.js to be
    Node-loadable) recovers the strikethrough price."""
    html_file = FIXTURES_DIR / "scheels_product.html"
    was_price_regex = r'class="[^"]*strike-through-price[^"]*"[^>]*>\s*\$?\(?([\d,]+\.\d{2})\)?'

    result = _run_extractor(
        html_file,
        page_url="https://www.scheels.com/p/st-croix-triumph-spinning-rod/123456.html",
        was_price_regex_source=was_price_regex,
    )

    assert result is not None
    assert result["title_raw"] == "St. Croix Triumph Spinning Rod"
    assert result["current_price_cents"] == 6497
    assert result["was_price_cents"] == 12999
    assert result["currency"] == "USD"
    assert result["condition"] == "NEW"
    assert result["product_url"] == "https://www.scheels.com/p/st-croix-triumph-spinning-rod/123456.html"


def test_scheels_fixture_without_site_config_still_gets_current_price():
    """No wasPriceRegex supplied -> JSON-LD-only extraction still works,
    just without the was-price. Proves the two extraction layers are
    independent."""
    html_file = FIXTURES_DIR / "scheels_product.html"
    result = _run_extractor(html_file, page_url="https://www.scheels.com/p/x.html")
    assert result is not None
    assert result["current_price_cents"] == 6497
    assert "was_price_cents" not in result or result.get("was_price_cents") is None


def test_academy_fixture_extracts_from_shared_real_fixture():
    """Reuses the SAME fixture the adapter test suite already commits at
    tests/fixtures/academy/ (see extension/lib/site-configs.js's docstring
    for why Academy has no wasPriceRegex: its product JSON-LD carries only
    the current price per the architecture doc's adapter matrix)."""
    assert ACADEMY_FIXTURE.exists(), "expected the existing academy adapter fixture to be present"
    result = _run_extractor(
        ACADEMY_FIXTURE, page_url="https://www.academy.com/p/shimano-stradic-fl-spinning-reel"
    )
    assert result is not None
    assert result["title_raw"] == "Shimano Stradic FL Spinning Reel"
    assert result["current_price_cents"] == 18997
    assert result["currency"] == "USD"
    assert result["condition"] == "NEW"
    assert result.get("was_price_cents") is None


def test_page_with_no_json_ld_returns_null():
    html_file = FIXTURES_DIR / "no_product_data.html"
    html_file.write_text("<html><body><p>Nothing here.</p></body></html>", encoding="utf-8")
    try:
        result = _run_extractor(html_file)
        assert result is None
    finally:
        html_file.unlink()


def test_malformed_json_ld_does_not_crash_and_returns_null():
    html_file = FIXTURES_DIR / "broken_json_ld.html"
    html_file.write_text(
        '<html><body><script type="application/ld+json">{not valid json</script></body></html>',
        encoding="utf-8",
    )
    try:
        result = _run_extractor(html_file)
        assert result is None
    finally:
        html_file.unlink()


TW_URL = "https://www.tacklewarehouse.com/catpage-CLEARRODSPP.html?utm=x"
TW_PRE_BLOCK = Path(__file__).parent / "fixtures" / "tackle_warehouse" / "clearance_rods.html"


def _run_listing(html_file: Path, page_url: str = TW_URL) -> list[dict]:
    result = subprocess.run(
        ["node", str(DRIVER), "--listing", str(html_file), page_url],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, f"node driver failed: {result.stderr}"
    return json.loads(result.stdout)


def test_tw_listing_returns_every_priced_card_and_skips_the_rest():
    """No was-price, price in cart, a range, was <= now, an off-site link and a commented-out
    card are all left out. HIDDEN is in the HTML, so the pure function keeps it; the content
    script is what drops cards that are not on screen."""
    items = _run_listing(FIXTURES_DIR / "tw_clearance_listing.html")
    got = [
        (i["raw"]["retailer_product_code"], i["current_price_cents"], i["was_price_cents"])
        for i in items
    ]
    assert got == [("SGBSG", 12997, 26999), ("DOM1", 109900, 219900), ("HIDDEN", 500, 1000)]


def test_tw_listing_payload_fields():
    first, second, _ = _run_listing(FIXTURES_DIR / "tw_clearance_listing.html")

    assert first["product_url"] == (
        "https://www.tacklewarehouse.com/"
        "Savage_Gear_Battletek_Series_Swimbait_Casting_Rods/descpage-SGBSG.html"
    )
    assert first["currency"] == "USD"
    assert first["raw"] == {
        "source": "listing_capture",
        "store_slug": "tackle_warehouse",
        "listing_url": "https://www.tacklewarehouse.com/catpage-CLEARRODSPP.html",
        "price_source": "dom",
        "was_price_label": "msrp",
        "retailer_product_code": "SGBSG",
        "image_url": "https://img.tacklewarehouse.com/watermark/rs.php?path=SGBSG-1.jpg&nw=200",
        "flag_label": "Clearance -51%",
        "brand": "Savage Gear",
        "category_label": "Rods",
    }

    # DOM-only card: relative link cleaned, entities decoded, lazy image preferred.
    assert second["product_url"] == "https://www.tacklewarehouse.com/Test_Rod/descpage-DOM1.html"
    assert second["title_raw"] == "Test Rod 6'10\" Med & Fast"
    assert second["variant_label_raw"] == "Spinning & Casting"
    assert second["raw"]["was_price_label"] == "was"
    assert second["raw"]["image_url"] == "https://img.tacklewarehouse.com/DOM1.jpg"


def test_tw_pre_block_fixture_is_read():
    items = _run_listing(TW_PRE_BLOCK)
    assert [(i["current_price_cents"], i["was_price_cents"]) for i in items] == [
        (12997, 26999),
        (9997, 14299),
    ]
    assert not any(i["product_url"].lower().endswith("%0d") for i in items)


def test_tw_listing_with_no_cards_returns_empty_list():
    assert _run_listing(FIXTURES_DIR / "scheels_product.html") == []


def test_background_sends_a_batch_one_at_a_time():
    result = subprocess.run(
        ["node", str(FIXTURES_DIR / "run_background.js")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, f"node driver failed: {result.stderr}"
    out = json.loads(result.stdout)

    # A 429 is retried, a 400 is counted and passed over, nothing is sent twice otherwise.
    assert out["mixed"]["sent"] == ["a", "a", "b", "c"]
    assert out["mixed"]["badge"] == "!"
    assert "2 saved, 1 failed, 1 cards skipped" in out["mixed"]["title"]
    # Server unreachable: stop after the first attempt.
    assert out["down"]["sent"] == ["a"]
    assert "3 not sent" in out["down"]["title"]
    assert out["clean"]["badge"] == "\u2713"
    assert out["empty"]["badge"] == "0"
