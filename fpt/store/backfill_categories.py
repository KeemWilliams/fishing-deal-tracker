"""Classifies the rows stored before categories existed: product category,
hidden flag and name, and listing photo. Safe to run again: a second run
changes nothing. Previous name and category are kept in `original_*`.

Run it with the crawl paused (`fpt backfill-categories`).
"""

from __future__ import annotations

from dataclasses import dataclass

from fpt.core.classify import APPAREL, OTHER
from fpt.store.categorize import category_of, set_category, should_change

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


def _listings(cur, product_ids: list[int]) -> dict[int, list[tuple[str, dict, str]]]:
    """product id -> (title, stored attributes, url) of its listings, oldest first."""
    cur.execute(
        """
        SELECT pv.product_id, l.title_raw, l.attributes_raw, l.url
        FROM listings l JOIN product_variants pv ON pv.id = l.variant_id
        WHERE pv.product_id = ANY(%s) ORDER BY l.id
        """,
        (product_ids,),
    )
    found: dict[int, list] = {}
    for product_id, title, meta, url in cur.fetchall():
        if (title or "").strip().lower() not in _NOT_A_NAME:
            found.setdefault(product_id, []).append((title.strip(), meta or {}, url))
    return found


def _target_category(name: str, listings: list, stored: str, changed_before: bool) -> str:
    # A listing that carries the store's product type says the most.
    title, meta, url = next(
        (item for item in listings if item[1].get("_shopify_product_type")),
        listings[0] if listings else (name, {}, ""),
    )
    new = category_of(title, meta, url)
    if new is None:
        return stored
    # What an earlier run or crawl set may be corrected; a category that came
    # from the crawl page itself is kept unless the product is clothing.
    if changed_before and new != OTHER:
        return new
    return new if should_change(stored, new) else stored


def _corrected(cur, product_ids: list[int]) -> set[int]:
    """Products still in the category migration 026 set by hand. Their titles
    often say nothing, or something else, so they are left as they are."""
    cur.execute("SELECT to_regclass('products_before_026')")
    if cur.fetchone()[0] is None:
        return set()
    cur.execute(
        "SELECT p.id FROM products p JOIN products_before_026 b ON b.product_id = p.id "
        "WHERE p.id = ANY(%s) AND p.category = b.moved_to",
        (product_ids,),
    )
    return {row[0] for row in cur.fetchall()}


def _batch(cur, after_id: int, result: BackfillResult) -> int | None:
    cur.execute(
        "SELECT id, name, category, is_hidden, original_category IS NOT NULL FROM products "
        "WHERE id > %s ORDER BY id LIMIT %s FOR UPDATE",
        (after_id, BATCH_SIZE),
    )
    rows = cur.fetchall()
    if not rows:
        return None
    ids = [row[0] for row in rows]
    listings, corrected = _listings(cur, ids), _corrected(cur, ids)
    for product_id, name, category, is_hidden, changed_before in rows:
        held = listings.get(product_id, [])
        target = (category if product_id in corrected
                  else _target_category(name, held, category, changed_before))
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
