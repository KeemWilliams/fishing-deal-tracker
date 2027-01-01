"""Keeps `products.category` and `is_hidden` right, and stops a reclassified
product from being stored twice.

A product is unique on (brand_id, category, model_key), so looking it up by the
category of the moment would create a second row as soon as the classification
differs. A listing already stored keeps its variant; a new one looks its
product up by (brand_id, model_key) whatever the category.
"""

from __future__ import annotations

from typing import Iterable, Mapping

from fpt.core import store_type
from fpt.core.classify import APPAREL, OTHER, classify
from fpt.store.bulk import rows_param
from fpt.store.slug import slugify


def category_of(name: str | None, meta: Mapping, url: str | None) -> str | None:
    """The store's product type (or what stands in for it) and the name."""
    kind = (meta.get("_shopify_product_type") or meta.get("_store_type")
            or store_type.from_url(url))
    return classify(name, kind) or ("hard_bait" if meta.get("_store_lure") else None)


def category_for(listing, hint: str) -> str:
    """The crawl page's hint only fills in when the listing says nothing."""
    name = listing.product_name or listing.title_raw
    return category_of(name, listing.meta_raw, listing.url) or hint


def should_change(stored: str, new: str) -> bool:
    """A specific stored category is kept: stores disagree, and only clothing
    must win over it."""
    return new != stored and new != OTHER and (stored == OTHER or new == APPAREL)


def stored_variants(cur, retailer_id: int, skus: list[str]) -> dict[str, tuple[int, str]]:
    """retailer_sku -> (variant_id, match_status) of listings already stored."""
    cur.execute(
        "SELECT retailer_sku, variant_id, match_status FROM listings "
        "WHERE retailer_id = %s AND retailer_sku = ANY(%s) AND variant_id IS NOT NULL",
        (retailer_id, skus),
    )
    return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def stored_products(cur, keys: Iterable[tuple[int, str, str]]) -> dict[tuple, int]:
    """(brand_id, category, model_key) -> id of the product that brand and model
    already have, preferring the same category."""
    keys = list(keys)
    cur.execute(
        """
        SELECT p.brand_id, p.model_key, p.category, p.id
        FROM products p
        JOIN jsonb_to_recordset(%s::jsonb) AS r(brand_id int, model_key text)
          ON p.brand_id = r.brand_id AND p.model_key = r.model_key
        ORDER BY p.id DESC
        """,
        (rows_param([{"brand_id": b, "model_key": m} for b, _, m in keys]),),
    )
    by_model: dict[tuple, dict[str, int]] = {}
    for brand_id, model_key, category, product_id in cur.fetchall():
        by_model.setdefault((brand_id, model_key), {})[category] = product_id
    found = {}
    for key in keys:
        held = by_model.get((key[0], key[2]))
        if held:
            found[key] = held.get(key[1]) or min(held.values())
    return found


def fill_brands(cur, wanted: Iterable[tuple[int, str | None]]) -> None:
    """`wanted`: (variant_id, brand a listing of it named). A product stored as
    'Unknown' takes it. The slug stays; a model_key another product of that
    brand holds gets this one's id as a suffix, as in `set_category`."""
    named = [
        {"variant_id": variant_id, "name": name.strip(),
         "name_key": slugify(name).replace("-", "_")}
        for variant_id, name in wanted
        if name and name.strip() and name.strip().lower() != "unknown"
    ]
    if not named:
        return
    cur.execute(
        """
        SELECT DISTINCT ON (p.id) p.id, r.name, r.name_key
        FROM jsonb_to_recordset(%s::jsonb) AS r(variant_id bigint, name text, name_key text)
        JOIN product_variants pv ON pv.id = r.variant_id
        JOIN products p ON p.id = pv.product_id
        JOIN brands b ON b.id = p.brand_id AND b.name_key = 'unknown'
        """,
        (rows_param(named),),
    )
    for product_id, name, name_key in cur.fetchall():  # once per product, ever
        cur.execute(
            "INSERT INTO brands (name, name_key) VALUES (%s, %s) "
            "ON CONFLICT (name_key) DO UPDATE SET name = brands.name RETURNING id",
            (name, name_key),
        )
        cur.execute(
            """
            UPDATE products p SET brand_id = %(brand)s,
              model_key = CASE WHEN EXISTS (
                  SELECT 1 FROM products q WHERE q.id <> p.id AND q.brand_id = %(brand)s
                    AND q.category = p.category AND q.model_key = p.model_key
                ) THEN p.model_key || '-p' || p.id ELSE p.model_key END
            WHERE p.id = %(id)s
            """,
            {"brand": cur.fetchone()[0], "id": product_id},
        )


def set_category(cur, product_id: int, category: str) -> None:
    """Changes one product's category, keeping the first original. If another
    product already holds (brand, category, model), this one's model_key gets
    its id as a suffix rather than failing the unique key."""
    cur.execute(
        """
        UPDATE products p SET
          original_category = COALESCE(p.original_category, p.category),
          category = %(category)s,
          is_hidden = (%(category)s = 'apparel'),
          model_key = CASE WHEN EXISTS (
              SELECT 1 FROM products q WHERE q.id <> p.id AND q.brand_id = p.brand_id
                AND q.category = %(category)s AND q.model_key = p.model_key
            ) THEN p.model_key || '-p' || p.id ELSE p.model_key END
        WHERE p.id = %(id)s AND p.category <> %(category)s
        """,
        {"id": product_id, "category": category},
    )


def apply_categories(cur, wanted: Iterable[tuple[int, str]]) -> Mapping[int, str]:
    """`wanted`: (variant_id, category a listing of it was classified as).
    Updates the products that need it and returns variant_id -> the category
    now stored, which the price bands and deal rules must use."""
    wanted = list(wanted)
    cur.execute(
        "SELECT pv.id, p.id, p.category FROM product_variants pv "
        "JOIN products p ON p.id = pv.product_id WHERE pv.id = ANY(%s)",
        ([variant_id for variant_id, _ in wanted],),
    )
    product_of, stored = {}, {}
    for variant_id, product_id, category in cur.fetchall():
        product_of[variant_id], stored[product_id] = product_id, category
    changes: dict[int, str] = {}
    for variant_id, category in wanted:
        product_id = product_of[variant_id]
        if should_change(changes.get(product_id, stored[product_id]), category):
            changes[product_id] = category
    for product_id, category in changes.items():
        set_category(cur, product_id, category)  # once per product, ever
        stored[product_id] = category
    return {variant_id: stored[product_id] for variant_id, product_id in product_of.items()}
