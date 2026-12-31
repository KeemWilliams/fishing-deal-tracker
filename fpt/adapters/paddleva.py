"""Appomattox River Company (paddleva.com) adapter.

Shopify storefront read via the shared `fpt/adapters/_shopify_collection.py`.
Sale collection handle `clearance`; Paddling gear more than fishing. See
knowledge/research/fishing-store-clearance-stock-2026-12-31.md. Was-prices are
the store's own claim.
"""

from __future__ import annotations

from fpt.adapters._shopify_collection import ShopifyCollectionAdapter

SELLER_KEY = "paddleva"
SELLER_NAME = "Appomattox River Company"
BASE_URL = "https://paddleva.com"
SALE_COLLECTION_HANDLE = "clearance"


class PaddleVAAdapter(ShopifyCollectionAdapter):
    def __init__(self) -> None:
        super().__init__(
            slug=SELLER_KEY,
            name=SELLER_NAME,
            base_url=BASE_URL,
            sale_collection_handle=SALE_COLLECTION_HANDLE,
        )
