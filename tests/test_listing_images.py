"""Product photos from Sportsman's Warehouse grid rows. Synthetic markup."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fpt.adapters.base import FetchRequest, FetchResponse, PageType
from fpt.adapters.sportsmans_warehouse import SportsmansWarehouseAdapter
from fpt.scheduler import listing_ingest

_URL = "https://www.sportsmans.com/deals-clearance/fishing-clearance/c/cat101209"


def _parse(image_markup: str):
    body = f"""<html><body><div class="product__listing">
    <div class="product-item js-product-item" data-product-code="p1" data-product-url="/x/p/p1">
      <img src="/_ui/responsive/common/images/wishlist.svg" class="smw-add-wish">
      {image_markup}
      <a class="name">Synthetic Lure</a>
      <div class="smw-sale-price displayed-price">$4.00
        <span class="price-before"><span class="price-strikethrough">10.00</span></span></div>
    </div></div></body></html>""".encode()
    request = FetchRequest(task_id=1, page_type=PageType.CLEARANCE_LISTING, url=_URL)
    response = FetchResponse(
        request=request, status=200, final_url=_URL, headers={}, body=body, elapsed_ms=1,
        fetched_at=datetime(2026, 12, 31, tzinfo=timezone.utc), egress_mode="DIRECT",
        snapshot_ref="images-test",
    )
    (item,) = SportsmansWarehouseAdapter().parse(response).discovered
    return item


def _img(src: str) -> str:
    return f'<img class="js-primary-image" src="{src}">'


@pytest.mark.parametrize(
    "src, expected",
    [
        ("/medias/lure-1.jpg", "https://www.sportsmans.com/medias/lure-1.jpg"),
        ("/medias/lure-1.jpg?context=abc", "https://www.sportsmans.com/medias/lure-1.jpg?context=abc"),
        ("https://www.sportsmans.com/medias/a.jpg", "https://www.sportsmans.com/medias/a.jpg"),
    ],
)
def test_primary_image_is_read_as_an_absolute_url(src, expected):
    assert _parse(_img(src)).image_url == expected


@pytest.mark.parametrize(
    "src",
    [
        "",
        "http://www.sportsmans.com/medias/a.jpg",
        "//evil.example/a.jpg",
        "https://evil.example/a.jpg",
        "data:image/gif;base64,R0lGOD",
        "javascript:alert(1)",
        "https://user:pw@www.sportsmans.com/medias/a.jpg",
        "https://www.sportsmans.com:8443/medias/a.jpg",
        "https://www.sportsmans.com:bad/medias/a.jpg",
        "/medias/" + "a" * 2100 + ".jpg",
        "/_ui/responsive/theme/images/missing-product.jpg",
    ],
)
def test_unusable_image_is_none_and_the_row_is_kept(src):
    assert _parse(_img(src)).image_url is None


def test_row_without_an_image_has_none_not_the_page_url():
    assert _parse("").image_url is None


def test_synthetic_listing_carries_the_image():
    listing = listing_ingest._build_synthetic_listing(
        _parse(_img("/medias/lure-1.jpg")), page_type=PageType.CLEARANCE_LISTING
    )
    assert listing.meta_raw["_image_url"] == "https://www.sportsmans.com/medias/lure-1.jpg"
    assert dict(listing.attributes_raw) == {}
