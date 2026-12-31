"""Small synthetic Shopify collection pages and one tick over them."""

from __future__ import annotations

import json
from datetime import datetime

from tests.integration._offline_day import PAGES, SavedPages, tick

KEY = PAGES["discounttackle"][0]


def variant(variant_id, price, was="100.00", available=True, sku=None, title="Default Title"):
    return {"id": variant_id, "sku": f"SKU{variant_id}" if sku is None else sku, "title": title,
            "option1": title, "price": price, "compare_at_price": was, "available": available}


def product(product_id, variants, title=None):
    return {"id": product_id, "handle": f"item-{product_id}", "title": title or f"Item {product_id}",
            "vendor": "Acme", "product_type": "Lures", "options": [{"name": "Color"}],
            "images": [{"src": f"https://cdn.shopify.com/{product_id}.jpg"}], "variants": variants}


def listing_body(products) -> bytes:
    return json.dumps({"products": products}).encode()


def run_shopify(monkeypatch, products, at: datetime, later_pages=None, bodies=None) -> dict:
    fetcher = SavedPages({KEY: listing_body(products), **(bodies or {})}, at, later_pages=later_pages)
    summary = tick(monkeypatch, ["discounttackle"], fetcher)
    summary["requested"] = fetcher.requested
    return summary


def rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()
