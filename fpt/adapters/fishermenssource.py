"""Fishermen's Source (fishermenssource.com) adapter.

Shopify storefront read via the shared `fpt/adapters/_shopify_collection.py`.
Sale collection handle `deals-of-the-week-under-5`; Rotating under-$5 tackle deals; the store has other `deals-of-the-week-NN`
collections that were not measured. See
knowledge/research/fishing-store-clearance-stock-2026-12-31.md. Was-prices are
the store's own claim.
"""

from __future__ import annotations

from fpt.adapters._shopify_collection import ShopifyCollectionAdapter

SELLER_KEY = "fishermenssource"
SELLER_NAME = "Fishermen's Source"
BASE_URL = "https://fishermenssource.com"
SALE_COLLECTION_HANDLE = "deals-of-the-week-under-5"


class FishermensSourceAdapter(ShopifyCollectionAdapter):
    def __init__(self) -> None:
        super().__init__(
            slug=SELLER_KEY,
            name=SELLER_NAME,
            base_url=BASE_URL,
            sale_collection_handle=SALE_COLLECTION_HANDLE,
        )
