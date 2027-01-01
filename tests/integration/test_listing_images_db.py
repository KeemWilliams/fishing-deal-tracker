"""A grid row's photo reaches `listings.image_url`, and survives a later
sweep that shows none. Throwaway Postgres only."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from fpt.adapters.base import ClaimedReferenceKind, FetchRequest, FetchResponse, PageType
from fpt.core.models import DiscoveredItem
from fpt.scheduler import listing_ingest
from fpt.store.observations import get_or_create_crawl_task

_LISTING = "https://www.sportsmans.com/deals-clearance/fishing-clearance/c/cat101209"
_IMAGE = "https://www.sportsmans.com/medias/synthetic-1.jpg"


def _sweep(db, item: DiscoveredItem, at: datetime) -> None:
    cur = db.cursor()
    cur.execute("SELECT id FROM retailers WHERE slug = 'sportsmans_warehouse'")
    retailer_id = cur.fetchone()[0]
    request = FetchRequest(task_id=1, page_type=PageType.CLEARANCE_LISTING, url=_LISTING)
    ref = f"images-test:{at.isoformat()}"
    response = FetchResponse(
        request=request, status=200, final_url=_LISTING, headers={}, body=b"<html></html>",
        elapsed_ms=1, fetched_at=at, egress_mode="DIRECT", snapshot_ref=ref,
    )
    task_id = get_or_create_crawl_task(
        cur, retailer_id=retailer_id, kind="DISCOVERY", page_type=PageType.CLEARANCE_LISTING,
        url=_LISTING, dedupe_key=ref,
    )
    listing_ingest.ingest_discovered_items_as_observations(
        db, retailer_id=retailer_id, retailer_slug="sportsmans_warehouse", category="other",
        page_type=PageType.CLEARANCE_LISTING, discovered=[item], response=response,
        adapter_version="1", crawl_task_id=task_id,
    )


def _stored_image(db) -> str | None:
    cur = db.cursor()
    cur.execute("SELECT image_url FROM listings WHERE retailer_sku = 'img-synthetic-1'")
    return cur.fetchone()[0]


def test_next_sweep_fills_the_image_and_a_blank_sweep_keeps_it(db):
    bare = DiscoveredItem(
        product_url="https://www.sportsmans.com/x/p/img-synthetic-1",
        retailer_product_code="img-synthetic-1", title_raw="Synthetic Image Lure",
        price_cents=400, price_is_range=False, claimed_reference_cents=1000,
        claimed_reference_kind=ClaimedReferenceKind.WAS, condition_hint=None,
        category_hint="other",
    )
    start = datetime.now(timezone.utc) - timedelta(hours=2)

    _sweep(db, bare, start)  # a product stored before photos were read
    assert _stored_image(db) is None

    _sweep(db, replace(bare, image_url=_IMAGE), start + timedelta(minutes=30))
    assert _stored_image(db) == _IMAGE

    _sweep(db, bare, start + timedelta(minutes=60))
    assert _stored_image(db) == _IMAGE
