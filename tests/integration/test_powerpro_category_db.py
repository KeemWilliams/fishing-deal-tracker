"""A PowerPro braid already stored as "other" is corrected by the next crawl,
so no data migration is needed."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import fpt.store.categorize as categorize
from tests.integration._fresh_db import fresh_db, template_db  # noqa: F401
from tests.integration._offline_day import SavedPages, tick

KEY = "fishshop.shimano.com/collections/last-cast-savings-powerpro/products.json"
BODY = json.dumps({"products": [{
    "id": 7001, "title": "PowerPro", "handle": "powerpro", "vendor": "PowerPro",
    "options": [{"name": "Test"}],
    "variants": [{"id": 70010, "sku": "SYN7001", "title": "5lb", "option1": "5lb",
                  "price": "10.00", "compare_at_price": "30.00", "available": True}],
}]}).encode()


def _categories(conn):
    return [row[0] for row in conn.execute("SELECT category FROM products").fetchall()]


def test_next_crawl_moves_a_stored_powerpro_to_line(fresh_db, monkeypatch):  # noqa: F811
    now = datetime.now(timezone.utc)
    with monkeypatch.context() as before_the_rule:
        before_the_rule.setattr(categorize, "classify", lambda name, product_type=None: None)
        tick(monkeypatch, ["powerpro"], SavedPages({KEY: BODY}, now - timedelta(hours=12)))
    assert _categories(fresh_db) == ["other"]

    tick(monkeypatch, ["powerpro"], SavedPages({KEY: BODY}, now))

    assert _categories(fresh_db) == ["line"]
