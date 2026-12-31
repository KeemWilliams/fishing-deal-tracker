"""Thorne Bros (www.thornebros.com) adapter.

Shopify storefront read via the shared `fpt/adapters/_shopify_collection.py`.
Sale collection handle `end-of-line-deals`; Mostly soft plastics and jigs. See
knowledge/research/fishing-store-clearance-stock-2026-12-31.md. Was-prices are
the store's own claim.
"""

from __future__ import annotations

from fpt.adapters._shopify_collection import ShopifyCollectionAdapter

SELLER_KEY = "thornebros"
SELLER_NAME = "Thorne Bros"
BASE_URL = "https://www.thornebros.com"
SALE_COLLECTION_HANDLE = "end-of-line-deals"


class ThorneBrosAdapter(ShopifyCollectionAdapter):
    def __init__(self) -> None:
        super().__init__(
            slug=SELLER_KEY,
            name=SELLER_NAME,
            base_url=BASE_URL,
            sale_collection_handle=SALE_COLLECTION_HANDLE,
        )
