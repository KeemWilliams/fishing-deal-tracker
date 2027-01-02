"""A paused store gets no request of any kind and appears in no public file,
while the other stores carry on and its stored prices stay."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import urlsplit

import pytest

import fpt.cli as cli_module
from deploy.list_crawlable_stores import crawl_legs
from fpt.core.models import FetchResponse
from fpt.export import runner
from fpt.export.storage import LocalStorage
from tests._paused import PAUSED_STORES

from ._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401
from ._harness import get_retailer_id, seed_crawl_task
from .test_export_history import Catalog

HOSTS = {
    "fishingonline": "www.fishingonline.com",
    "thornebros": "www.thornebros.com",
    "mossycreek": "mossycreekflyfishing.com",
}
ACTIVE, ACTIVE_HOST = "discounttackle", "discounttackle.com"


class Recorder:
    """Answers every request offline and remembers what was asked."""

    def __init__(self):
        self.urls: list[str] = []

    def fetch(self, request, egress, user_agent, timeout_s):
        self.urls.append(request.url)
        robots = request.url.endswith("/robots.txt")
        return FetchResponse(
            request=request, status=200 if robots else 404, final_url=request.url, headers={},
            body=b"User-agent: *\nDisallow:\n" if robots else b"", elapsed_ms=1,
            fetched_at=datetime.now(timezone.utc), egress_mode="DIRECT", snapshot_ref="offline",
        )


def test_paused_stores_are_not_crawled_or_exported(fresh_db, tmp_path):  # noqa: F811
    assert set(HOSTS) == PAUSED_STORES
    cur = fresh_db.cursor()
    stores = {s["slug"] for s in cli_module._enabled_retailers()}
    assert ACTIVE in stores and not stores & PAUSED_STORES
    legs = crawl_legs(cli_module._enabled_retailers())
    assert not PAUSED_STORES & {slug for leg in legs for slug in leg["stores"].split(",")}

    # A product page queued before the pause must stay unfetched.
    for slug, host in HOSTS.items():
        task = seed_crawl_task(
            cur, retailer_id=get_retailer_id(cur, slug), kind="CONFIRM", page_type="PRODUCT",
            url=f"https://{host}/products/queued", dedupe_key=f"queued-{slug}",
        )
        cur.execute("UPDATE crawl_tasks SET status = 'QUEUED', finished_at = NULL, outcome = NULL, "
                    "not_before = now() - interval '1 hour' WHERE id = %s", (task,))

    fetcher = Recorder()
    cli_module.run_tick(fetcher=fetcher, resolver=RESOLVER, sleep_fn=lambda s: None)
    asked = {urlsplit(url).netloc for url in fetcher.urls}
    assert ACTIVE_HOST in asked
    assert f"https://{ACTIVE_HOST}/robots.txt" in fetcher.urls
    assert not [u for u in fetcher.urls
                if any(h.removeprefix("www.") in urlsplit(u).netloc for h in HOSTS.values())]
    for slug in PAUSED_STORES:
        with pytest.raises(cli_module.UnknownOrDisabledStore):
            cli_module.run_tick(only=slug, fetcher=fetcher, resolver=RESOLVER)

    # Stored prices and ACTIVE deals from before the pause, some on a shared product.
    active = Catalog(fresh_db, ACTIVE, f"https://{ACTIVE_HOST}")
    shared = active.dealt("rod-shared", 55.0)
    for i, (slug, host) in enumerate(sorted(HOSTS.items())):
        paused = Catalog(fresh_db, slug, f"https://{host}")
        offer = paused.offer(shared, f"{slug}-shared")
        paused.deal(offer, paused.seen(offer, 1100 + i), 1100 + i, 60.0)
        paused.dealt(f"rod-only-{slug}", 55.0)
    observations = cur.execute("SELECT count(*) FROM price_observations").fetchone()[0]

    outcome = runner.run_export(fresh_db, LocalStorage(tmp_path))

    assert outcome.promoted, outcome.gate_failures
    latest = tmp_path / "latest"
    everything = "".join(p.read_text(encoding="utf-8") for p in latest.rglob("*.json"))
    for slug, host in HOSTS.items():
        assert slug not in everything and host.removeprefix("www.") not in everything
    assert sorted(p.name for p in (latest / "products").iterdir()) == ["rod-shared.json"]
    variant = json.loads((latest / "products" / "rod-shared.json").read_text())["variants"][0]
    assert [(o["retailer_slug"], o["price_cents"]) for o in variant["offers"]] == [(ACTIVE, 5000)]
    assert [(p["retailer_slug"], p["price_cents"]) for p in variant["history"]] == [(ACTIVE, 5000)]
    meta = json.loads((latest / "meta.json").read_text())
    assert {r["slug"] for r in meta["retailers"]} == stores
    assert meta["counts"]["products"] == 1 and meta["counts"]["claimed_deals"] == 1
    assert cur.execute("SELECT count(*) FROM price_observations").fetchone()[0] == observations
