"""Category hints a store gives outside its product type, and the brand on a
Sportsman's Warehouse grid row."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fpt.adapters.base import FetchRequest, FetchResponse, PageType
from fpt.adapters.shimano import ShimanoAdapter
from fpt.adapters.sportsmans_warehouse import SportsmansWarehouseAdapter
from fpt.core.classify import classify
from fpt.scheduler.listing_ingest import _build_synthetic_listing
from fpt.store.categorize import category_for

_SW = "https://www.sportsmans.com/fishing-gear-supplies"


@pytest.mark.parametrize("name, expected", [
    ("Trojan Motive SCS225 Battery", "electronics"),
    ("Humminbird PC 10 Power Cable", "electronics"),
    ("Minn Kota On-Board Precision Charger", "electronics"),
    ("Acme Battery Box", "other"),
    ("Lost Creek Teardrop Float Tube", "other"),
    ("Z-Man Llama TubeZ Tube Bait", "soft_bait"),
    ("Bubba Hook Extractor - 12in", "tools"),
    ("Lost Creek Soft Grip Hook File and Forcep", "tools"),
    ("P-Line Fishing Tool Combo Kit - 8pc", "tools"),
    ("Abu Garcia Max Pro Combo", "combo"),
    ("Evergreen Last Ace 140 (Line-Thru)", None),
    ("BUTTERFLY FLAT FALL", "hard_bait"),
])
def test_names_that_were_filed_wrong(name, expected):
    assert classify(name) == expected


def _listing(url="https://example.test/p", name="Zzyx 9", **meta):
    item = type("L", (), {})()
    item.url, item.product_name, item.title_raw, item.meta_raw = url, name, name, meta
    return item


@pytest.mark.parametrize("path, name, expected", [
    ("lures-bait/hard-baits", "SPRO KGB Chad Shad 180", "hard_bait"),
    ("fly-fishing/fly-line", "Scientific Anglers Amplitude Trout Taper", "line"),
    ("tackle-storage/soft-tackle-boxes", "Lew's MACH HatchPack", "tackle_storage"),
    ("lures-bait/soft-baits", "Berkley Bass Bait Box Kit - 39 Piece", "soft_bait"),
    ("fishing-accessories/nets", "Zzyx 9", "other"),
])
def test_the_store_folder_in_a_sportsmans_url_is_a_product_type(path, name, expected):
    assert category_for(_listing(f"{_SW}/{path}/item/p/p1", name), "other") == expected


def test_a_folder_in_another_stores_url_says_nothing():
    assert category_for(_listing("https://x.test/hard-baits/item/p/p1"), "other") == "other"


def _shimano(tags, title, product_type=""):
    import json

    body = json.dumps({"products": [{
        "id": 1, "handle": "h", "title": title, "vendor": "Shimano", "tags": tags,
        "product_type": product_type,
        "variants": [{"id": 2, "sku": "S", "title": "A", "price": "10.00",
                      "compare_at_price": "30.00", "available": True}],
    }]}).encode()
    adapter = ShimanoAdapter()
    request = FetchRequest(task_id=1, page_type=PageType.CLEARANCE_LISTING,
                           url="https://fishshop.shimano.com/collections/x/products.json",
                           params={}, render_js=False)
    response = FetchResponse(
        request=request, status=200, final_url=request.url, headers={}, body=body,
        elapsed_ms=1, fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="r")
    return adapter.parse(response).listings[0]


@pytest.mark.parametrize("tags, title, expected", [
    (["tec_HI-POWERX_RD"], "TEREZ BW FULL ROLLER UNI BUTT", "rod"),
    (["tec_HAGANEGEAR_RL_SP"], "STELLA SW C", "reel"),
    (["freshwater_lure"], "MC 60 SR", "hard_bait"),
    (["freshwater_lure"], "DRIFT WORM", "soft_bait"),  # the name outranks a lure tag
    (["category:Reels"], "Power Handle Accessory", "other"),
])
def test_shopify_tags_stand_in_for_a_missing_product_type(tags, title, expected):
    assert category_for(_shimano(tags, title), "other") == expected


def test_a_product_type_outranks_the_tags():
    assert category_for(_shimano(["tec_X_RD"], "Zzyx 9", "Fishing Reels"), "other") == "reel"


def test_sportsmans_warehouse_brand_reaches_the_listing():
    cell = (
        '<div class="product-item js-product-item" data-product-code="p1" '
        'data-product-url="https://www.sportsmans.com/a/p/p1">'
        '<a class="name" data-brand="Acme &amp; Sons">Acme Spoon</a>'
        '<div class="smw-sale-price displayed-price">$2.00'
        '<span class="price-before"><span class="price-strikethrough">6.00</span></span></div></div>'
    )
    request = FetchRequest(task_id=1, page_type=PageType.CLEARANCE_LISTING, url=f"{_SW}/c",
                           params={}, render_js=False)
    response = FetchResponse(
        request=request, status=200, final_url=request.url, headers={},
        body=f"<html><body>{cell}</body></html>".encode(), elapsed_ms=1,
        fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="r")
    item = SportsmansWarehouseAdapter().parse(response).discovered[0]
    listing = _build_synthetic_listing(item, page_type=PageType.CLEARANCE_LISTING)
    assert listing.brand_raw == "Acme & Sons"
