"""Mud Hole (mudhole.com) adapter.

Shopify storefront read via the shared `fpt/adapters/_shopify_collection.py`.
Sale collection handle `clearance`; mostly rod-building parts (guides, tops,
grips), which fpt/core/classify.py keeps out of the rod and reel categories.
Was-prices are the store's own claim.
"""

from __future__ import annotations

from fpt.adapters._shopify_collection import ShopifyCollectionAdapter

SELLER_KEY = "mudhole"
SELLER_NAME = "Mud Hole"
BASE_URL = "https://mudhole.com"
SALE_COLLECTION_HANDLE = "clearance"


class MudHoleAdapter(ShopifyCollectionAdapter):
    def __init__(self) -> None:
        super().__init__(
            slug=SELLER_KEY,
            name=SELLER_NAME,
            base_url=BASE_URL,
            sale_collection_handle=SALE_COLLECTION_HANDLE,
        )
