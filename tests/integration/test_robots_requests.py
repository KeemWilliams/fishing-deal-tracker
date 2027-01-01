"""Every request the crawl makes is checked against robots.txt first: listing,
queued product endpoint and redirect target. Local server, throwaway database."""

from __future__ import annotations

from ._fresh_db import fresh_db, template_db  # noqa: F401
from .test_crawl_refusals import OK_PAGE, PENN, run, stores  # noqa: F401

CONFIRM_URL = f"https://{PENN}/products/item-1"


def _asked(stores, path: str) -> bool:  # noqa: F811
    return any(path in p for _, p in stores.log)


def test_a_queued_product_is_judged_on_the_endpoint_really_asked(fresh_db, stores):  # noqa: F811
    stores.robots[PENN] = (200, {}, b"User-agent: *\nDisallow: /*.js$\n")
    fresh_db.execute(
        """INSERT INTO crawl_tasks (retailer_id, kind, priority, page_type, url, dedupe_key, status)
           SELECT id, 'CONFIRM', 10, 'PRODUCT', %s, 'k', 'QUEUED' FROM retailers WHERE slug = 'penn'""",
        (CONFIRM_URL,),
    )
    run(stores, "penn")
    assert not _asked(stores, "/products/item-1")
    status = fresh_db.execute("SELECT status FROM crawl_tasks WHERE dedupe_key = 'k'").fetchone()[0]
    assert status == "SKIPPED_ROBOTS"


def test_a_redirect_to_a_disallowed_path_is_not_requested(fresh_db, stores):  # noqa: F811
    stores.robots[PENN] = (200, {}, b"User-agent: *\nDisallow: /private\n")
    stores.listing[PENN] = [(301, {"Location": "/private/list"}, b""), OK_PAGE]
    summary = run(stores, "penn")
    assert not _asked(stores, "/private")
    assert summary["results"]["failed"] == ["penn"]
