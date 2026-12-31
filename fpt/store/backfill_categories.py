"""Classifies the rows stored before categories existed: product category,
hidden flag and name, and listing photo. Safe to run again: a second run
changes nothing. Previous name and category are kept in `original_*`.

Run it with the crawl paused (`fpt backfill-categories`).
"""

from __future__ import annotations

from dataclasses import dataclass

from fpt.core.classify import APPAREL, OTHER, classify
from fpt.store.categorize import set_category, should_change

BATCH_SIZE = 200
# What a store puts where there is no title.
_NOT_A_NAME = ("", "default", "default title")


@dataclass
class BackfillResult:
    products: int = 0
    recategorised: int = 0
    renamed: int = 0
    hidden_changed: int = 0
    images: int = 0


def _listings(cur, product_ids: list[int]) -> dict[int, list[tuple[str, str | None]]]:
    """product id -> (title, store product type) of its listings, oldest first."""
    cur.execute(
        """
        SELECT pv.product_id, l.title_raw, l.attributes_raw->>'_shopify_product_type'
        FROM listings l JOIN product_variants pv ON pv.id = l.variant_id
        WHERE pv.product_id = ANY(%s) ORDER BY l.id
        """,
        (product_ids,),
    )
    found: dict[int, list] = {}
    for product_id, title, product_type in cur.fetchall():
        if (title or "").strip().lower() not in _NOT_A_NAME:
            found.setdefault(product_id, []).append((title.strip(), product_type))
    return found


def _target_category(name: str, listings: list, stored: str, changed_before: bool) -> str:
    # A listing that carries the store's product type says the most.
    product_type = next((kind for _, kind in listings if kind), None)
    title = next((t for t, kind in listings if kind == product_type), name)
    new = classify(title, product_type)
    if new is None:
        return stored
    # What an earlier run or crawl set may be corrected; a category that came
    # from the crawl page itself is kept unless the product is clothing.
    if changed_before and new != OTHER:
        return new
    return new if should_change(stored, new) else stored


def _batch(cur, after_id: int, result: BackfillResult) -> int | None:
    cur.execute(
        "SELECT id, name, category, is_hidden, original_category IS NOT NULL FROM products "
        "WHERE id > %s ORDER BY id LIMIT %s FOR UPDATE",
        (after_id, BATCH_SIZE),
    )
    rows = cur.fetchall()
    if not rows:
        return None
    listings = _listings(cur, [row[0] for row in rows])
    for product_id, name, category, is_hidden, changed_before in rows:
        held = listings.get(product_id, [])
        target = _target_category(name, held, category, changed_before)
        if target != category:
            set_category(cur, product_id, target)
            result.recategorised += 1
        if held and held[0][0] != name:
            cur.execute(
                "UPDATE products SET original_name = COALESCE(original_name, name), name = %s "
                "WHERE id = %s",
                (held[0][0], product_id),
            )
            result.renamed += 1
        cur.execute(
            "UPDATE products SET is_hidden = (category = %s) "
            "WHERE id = %s AND is_hidden <> (category = %s)",
            (APPAREL, product_id, APPAREL),
        )
        if (target == APPAREL) != is_hidden:
            result.hidden_changed += 1
    result.products += len(rows)
    return rows[-1][0]


def backfill(conn) -> BackfillResult:
    """One transaction per batch, so a stopped run keeps what it finished."""
    result = BackfillResult()
    last_id: int | None = 0
    while last_id is not None:
        with conn.transaction():
            last_id = _batch(conn.cursor(), last_id, result)
    with conn.transaction():
        cur = conn.cursor()
        cur.execute(
            "UPDATE listings SET image_url = attributes_raw->>'_shopify_image_url' "
            "WHERE image_url IS NULL AND attributes_raw->>'_shopify_image_url' ~ '^https://'"
        )
        result.images = cur.rowcount
    return result
