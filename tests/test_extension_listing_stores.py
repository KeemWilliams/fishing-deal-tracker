"""Each store's clearance-listing config in extension/lib/site-configs.js, run over a small
hand-written fixture. This proves the config shape works, NOT that the selectors match the live
site: apart from Tackle Warehouse's, no entry has been checked against a saved page.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from fpt.private_lane.stores import STORES, store_for_host

ROOT = Path(__file__).parent.parent
FIXTURES_DIR = Path(__file__).parent / "fixtures" / "_browser_capture"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

_DUMP_CONFIGS = """
const c = require(process.argv[1]).SITE_CONFIGS;
console.log(JSON.stringify(Object.entries(c).filter(([, v]) => v.listing).map(([host, v]) => ({
  host, slug: v.listing.storeSlug, url: v.listing.clearanceUrl, regex: v.listing.pathRegex.source,
}))));
"""


def _node(*args: str) -> object:
    result = subprocess.run(
        ["node", *args], capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert result.returncode == 0, f"node failed: {result.stderr}"
    return json.loads(result.stdout)


def _configs() -> list[dict]:
    if shutil.which("node") is None:
        return []
    return _node("-e", _DUMP_CONFIGS, str(ROOT / "extension" / "lib" / "site-configs.js"))


CONFIGS = _configs()
NEW_STORES = sorted(s.slug for s in STORES if s.slug != "tackle_warehouse")


def _config(slug: str) -> dict:
    return next(c for c in CONFIGS if c["slug"] == slug)


def _matches_manifest(url: str, patterns: list[str]) -> bool:
    return any(re.fullmatch(re.escape(p).replace(r"\*", ".*"), url) for p in patterns)


def test_every_backend_store_has_a_listing_config():
    assert {c["slug"] for c in CONFIGS} == {s.slug for s in STORES}


@pytest.mark.parametrize("slug", [s.slug for s in STORES])
def test_clearance_url_is_covered_by_the_config_and_manifest(slug):
    config = _config(slug)
    url = urlsplit(config["url"])
    assert url.hostname == config["host"]
    assert store_for_host(url.hostname).slug == slug
    assert re.search(config["regex"], url.path)

    manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert _matches_manifest(config["url"], manifest["content_scripts"][0]["matches"])
    assert _matches_manifest(config["url"], manifest["host_permissions"])


@pytest.mark.parametrize("slug", NEW_STORES)
def test_fixture_yields_the_one_priced_card(slug):
    page_url = _config(slug)["url"]
    items = _node(
        str(FIXTURES_DIR / "run_extractor.js"),
        "--listing",
        str(FIXTURES_DIR / f"listing_{slug}.html"),
        page_url,
    )

    assert len(items) == 1
    item = items[0]
    assert item["title_raw"] == "Test Spinning Rod"
    assert (item["current_price_cents"], item["was_price_cents"]) == (6497, 12999)
    assert urlsplit(item["product_url"]).hostname == urlsplit(page_url).hostname
    assert item["raw"]["source"] == "listing_capture"
    assert item["raw"]["store_slug"] == slug
    assert item["raw"]["price_source"] == "dom"
    assert item["raw"]["image_url"].startswith("https://")


def test_split_superscript_cents_are_not_read_as_dollars(tmp_path):
    """"$<span>64</span><sup>97</sup>" must be skipped, not saved as $6,497."""
    card = (
        '<div class="product-card"><a class="product-title" href="/p/x">Rod</a>'
        '<span class="price-sale">$<span>64</span><sup>97</sup></span>'
        '<span class="price-original">$<span>129</span><sup>99</sup></span></div>'
    )
    page = tmp_path / "split.html"
    page.write_text(card, encoding="utf-8")
    url = _config("dicks")["url"]
    assert _node(str(FIXTURES_DIR / "run_extractor.js"), "--listing", str(page), url) == []
