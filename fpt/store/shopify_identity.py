"""Which stored listing a Shopify variant is.

Earlier runs keyed a listing by SKU (product page) or by product id (collection
grid row). A variant keeps whichever row already holds it, so price history and
open deals carry over; only a variant seen for the first time gets a new row.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from fpt.adapters.base import ParsedListing


@dataclass
class _Row:
    listing_id: int
    retailer_sku: str
    url: str
    variant_id: str | None


class ShopifyListingIndex:
    """One retailer's stored listings, loaded once per fetched page."""

    def __init__(self, cur, retailer_id: int):
        cur.execute(
            "SELECT id, retailer_sku, url, attributes_raw->>'_shopify_variant_id' "
            "FROM listings WHERE retailer_id = %s",
            (retailer_id,),
        )
        self._by_sku: dict[str, _Row] = {}
        self._by_variant: dict[str, _Row] = {}
        for row in cur.fetchall():
            self.remember(*row)

    def remember(self, listing_id: int, retailer_sku: str, url: str, variant_id: str | None) -> None:
        row = _Row(listing_id, retailer_sku, url, variant_id)
        self._by_sku[retailer_sku] = row
        if variant_id:
            self._by_variant[variant_id] = row

    def find(self, listing: ParsedListing) -> _Row | None:
        meta = listing.meta_raw
        variant_id = meta["_shopify_variant_id"]
        if variant_id in self._by_variant:
            return self._by_variant[variant_id]
        keys = [meta.get("_shopify_sku"), variant_id]
        if meta.get("_shopify_single_variant"):
            keys.append(listing.retailer_product_code)  # the old grid row
        for key in keys:
            row = self._by_sku.get(key) if key else None
            if row is not None and row.url == listing.url and row.variant_id is None:
                return row
        return None

    def sku_for(self, listing: ParsedListing) -> str:
        """The stored row's key, else the SKU if no other row has it (stores
        reuse SKUs across products), else the variant id."""
        row = self.find(listing)
        if row is not None:
            return row.retailer_sku
        sku = listing.meta_raw.get("_shopify_sku")
        return sku if sku and sku not in self._by_sku else listing.meta_raw["_shopify_variant_id"]


def stored_offer_keys(cur, listing_ids: list[int]) -> dict[int, tuple[str, str]]:
    """listing id -> (offer_key, seller_key) of the offer a reused row keeps."""
    if not listing_ids:
        return {}
    cur.execute(
        """
        SELECT DISTINCT ON (o.listing_id) o.listing_id, o.offer_key, s.seller_key
        FROM offers o JOIN sellers s ON s.id = o.seller_id
        WHERE o.listing_id = ANY(%s) AND o.condition = 'NEW'
        ORDER BY o.listing_id, o.is_active DESC, (o.offer_key LIKE '%%|grid'), o.id
        """,
        (listing_ids,),
    )
    return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def adopt_existing_offer(listing: ParsedListing, keys: tuple[str, str] | None) -> ParsedListing:
    """A reused row keeps its offer key and seller, so its history continues."""
    if keys is None:
        return listing
    offers = tuple(replace(offer, offer_key=keys[0], seller_key=keys[1]) for offer in listing.offers)
    return replace(listing, offers=offers)


def superseded_offer_ids(cur, *, retailer_id: int, urls: list[str], kept_listing_ids: list[int]) -> list[int]:
    """Offers for these product pages that stand for no single variant: the old
    grid row (cheapest variant of the product) and the old blank-SKU row (all
    SKU-less variants merged). Deactivates them and returns their ids."""
    if not urls:
        return []
    cur.execute(
        """
        UPDATE offers o SET is_active = false, vanished_at = now()
        FROM listings l
        WHERE l.id = o.listing_id AND l.retailer_id = %s AND l.url = ANY(%s) AND o.is_active
          AND NOT (l.id = ANY(%s::bigint[]))
          AND (o.offer_key LIKE '%%|grid' OR l.retailer_sku = '')
        RETURNING o.id
        """,
        (retailer_id, urls, kept_listing_ids),
    )
    return [row[0] for row in cur.fetchall()]
