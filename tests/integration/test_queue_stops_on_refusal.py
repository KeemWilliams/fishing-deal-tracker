"""A 403 or 429 from any request ends the product queue, including one drawn by
another host's robots.txt. Local server, throwaway database."""

from __future__ import annotations

import pytest

import fpt.cli as cli_module

from ._fresh_db import fresh_db, template_db  # noqa: F401
from .test_crawl_refusals import PENN, refuse, run, stores  # noqa: F401

OTHER = "shop.pennfishing.com"


@pytest.mark.parametrize("status", [403, 429])
def test_nothing_is_asked_after_another_hosts_robots_txt_refuses(
    fresh_db, stores, monkeypatch, status  # noqa: F811
):
    penn = next(r for r in cli_module._enabled_retailers() if r["slug"] == "penn")
    monkeypatch.setattr(
        cli_module, "_enabled_retailers", lambda: [{**penn, "allowed_hosts": [PENN, OTHER]}]
    )
    stores.robots[OTHER] = refuse(status=status)
    for priority, host, item in ((1, OTHER, "first"), (2, PENN, "second")):
        fresh_db.execute(
            """INSERT INTO crawl_tasks (retailer_id, kind, priority, page_type, url, dedupe_key, status)
               SELECT id, 'CONFIRM', %s, 'PRODUCT', %s, %s, 'QUEUED' FROM retailers WHERE slug = 'penn'""",
            (priority, f"https://{host}/products/{item}", item),
        )

    run(stores, "penn")

    assert (OTHER, "/robots.txt") in stores.log
    assert not [path for _, path in stores.log if "/products/" in path and "collections" not in path]
