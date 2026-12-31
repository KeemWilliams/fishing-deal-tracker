"""One offline day: real `fpt tick` and export against a private database, with
every request answered from a saved page. Crawl pages come from the migrations,
so this exercises what a real run would request. No network."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml

import fpt.cli as cli_module
from fpt.core.models import FetchResponse
from fpt.export import runner
from tests.integration._fresh_db import RESOLVER, fresh_db

FIXTURES = Path(__file__).parent.parent / "fixtures"
REAL = FIXTURES / "real_pages"
CONFIG = Path(__file__).parent.parent.parent / "config" / "retailers.yaml"

# store -> (host and path of its crawl page, saved page). The two Shopify pages
# were saved from other Shopify stores (same JSON shape) and are served here as
# if they came from a configured one.
PAGES = {
    "discounttackle": ("discounttackle.com/collections/clearance/products.json",
                       REAL / "shopify_tackleshack_sale.json"),
    "fishingonline": ("www.fishingonline.com/collections/sale/products.json",
                      REAL / "shopify_carolina_clearance.json"),
    "jackall": ("fishshop.shimano.com/collections/last-cast-savings-jackall/products.json",
                FIXTURES / "jackall" / "collection_sale.json"),
    "sportsmans_warehouse": ("www.sportsmans.com/deals-clearance/fishing-clearance/c/cat101209",
                             REAL / "sportsmans_warehouse_clearance.html"),
    "sportsmans_guide": ("www.sportsmansguide.com/productlist",
                         FIXTURES / "sportsmans_guide" / "fishdeals.html"),
}


@contextmanager
def private_db(template_db, monkeypatch):
    """The `fresh_db` fixture's database, for a wider fixture scope."""
    yield from fresh_db.__wrapped__(template_db, monkeypatch)


def shopify_products(path: Path) -> list[dict]:
    return json.loads(path.read_bytes())["products"]


def store_config(slug: str) -> dict:
    """The store's real config entry, with the politeness delay removed."""
    retailers = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["retailers"]
    cfg = dict(next(r for r in retailers if r["slug"] == slug))
    cfg["enabled"] = True
    cfg["policy"] = {**cfg["policy"], "min_delay_s": 0.001, "jitter_s": 0,
                     "max_requests_per_hour": 9000, "max_requests_per_day": 9000}
    return cfg


class SavedPages:
    """Fetcher serving `bodies` by host+path. A request for page 2 or later of a
    listing gets an empty 404 unless `later_pages` supplies it."""

    def __init__(self, bodies: dict[str, bytes], at: datetime, later_pages=None):
        self.bodies = bodies
        self.at = at
        self.later_pages = later_pages or {}
        self.requested: list[str] = []

    def fetch(self, request, egress, user_agent, timeout_s):
        parts = urlsplit(request.url)
        key = f"{parts.netloc}{parts.path}"
        page = int(parse_qs(parts.query).get("page", ["1"])[0])
        if parts.path == "/robots.txt":
            body = b"User-agent: *\nDisallow:\n"
        else:
            self.requested.append(request.url)
            if page >= 2 and "sportsmans" not in key:
                body = self.later_pages.get((key, page))
            elif "page=" in parts.query and "sportsmans.com" in key:
                body = None
            else:
                body = self.bodies.get(key)
        return FetchResponse(
            request=request, status=404 if body is None else 200, final_url=request.url,
            headers={}, body=body or b"", elapsed_ms=1, fetched_at=self.at, egress_mode="DIRECT",
            snapshot_ref=f"saved:{request.url}:{self.at.isoformat()}",
        )


def tick(monkeypatch, slugs, fetcher) -> dict:
    monkeypatch.setattr(cli_module, "_enabled_retailers", lambda: [store_config(s) for s in slugs])
    summary = cli_module.run_tick(fetcher=fetcher, now=fetcher.at, resolver=RESOLVER,
                                  sleep_fn=lambda s: None)
    assert summary["db"].startswith("connected"), summary["db"]
    return summary


def saved_bodies(slugs) -> dict[str, bytes]:
    return {PAGES[s][0]: PAGES[s][1].read_bytes() for s in slugs}


def two_runs(monkeypatch, slugs, *, bodies=None, hours_ago=(12, 0)) -> list[dict]:
    """The scheduled day: the same stores crawled twice."""
    bodies = bodies or saved_bodies(slugs)
    now = datetime.now(timezone.utc)
    return [tick(monkeypatch, slugs, SavedPages(bodies, now - timedelta(hours=h))) for h in hours_ago]


def export_deals(conn) -> list[dict]:
    """The deals an export run would publish right now."""
    _, feed, _ = runner.build_export_documents(conn, generated_at=datetime.now(timezone.utc))
    return feed["deals"]


def export_second_tier_deals(conn) -> list[dict]:
    """The 30-49.99% deals, which an export writes to their own file."""
    now = datetime.now(timezone.utc)
    rows = runner.queries.fetch_active_deal_rows(conn, now=now, second_tier=True)
    return runner.build.build_deals_feed(rows, generated_at=now)["deals"]


def handle_of(deal: dict) -> str:
    return urlsplit(deal["retailer_url"]).path.rstrip("/").rsplit("/", 1)[-1]
