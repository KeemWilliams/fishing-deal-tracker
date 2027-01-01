"""A listing read with nothing qualifying on it counts as read; one the parser
may no longer understand does not. Local server, throwaway database."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fpt.export import runner

from ._fresh_db import fresh_db, template_db  # noqa: F401
from .test_crawl_refusals import run, stores  # noqa: F401

GUIDE = "www.sportsmansguide.com"


def page(*tiles: str) -> tuple:
    body = f'<html><body><div class="plp-grid-items products-grouping">{"".join(tiles)}</div></body></html>'
    return (200, {}, body.encode())


def tile(badge: str | None, *, inner: str = "") -> str:
    banner = "" if badge is None else f'<div class="image-banner">{badge}</div>'
    return (
        f'<div class="product-tile">{banner}<a class="anchor-container" href="/product/index/x?a=1" pid="1">'
        f'<div class="product-name"><span>Reel</span></div>{inner}</a></div>'
    )


def guide_meta(conn) -> dict:
    meta, _, _ = runner.build_export_documents(conn, generated_at=datetime.now(timezone.utc))
    return next(r for r in meta["retailers"] if r["slug"] == "sportsmans_guide")


def test_tiles_with_other_badges_only_are_a_good_read(fresh_db, stores):  # noqa: F811
    stores.listing[GUIDE] = [page(tile("Members Only Deal"), tile(None), tile("Members Only Save 25%"))]
    summary = run(stores, "sportsmans_guide")
    assert summary["results"]["empty"] == ["sportsmans_guide"]
    assert summary["results"]["failed"] == []
    meta = guide_meta(fresh_db)
    assert meta["last_successful_fetch_at"] is not None
    assert meta["stale"] is False


@pytest.mark.parametrize(
    "answer",
    [
        page(tile(None), tile(None)),  # the badge element is gone
        page(tile("On Sale")),  # a qualifying tile whose prices cannot be read
        page(tile("Members Only Deal"), tile("Clearance")),
        page(),  # no tiles at all
        (200, {}, b"<html><body><h1>Our new look</h1></body></html>"),
    ],
    ids=["no-badges", "unreadable-price", "mixed", "no-tiles", "redesign"],
)
def test_a_page_the_parser_may_not_understand_is_not_a_read(fresh_db, stores, answer):  # noqa: F811
    stores.listing[GUIDE] = [answer]
    summary = run(stores, "sportsmans_guide")
    assert summary["results"]["empty"] == [] and summary["results"]["ok"] == []
    assert guide_meta(fresh_db)["last_successful_fetch_at"] is None
