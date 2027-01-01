"""The writes of one store page's variants, a fixed number of statements
whatever the page holds. Each mirrors its one-row function in
`fpt.store.catalog`, `listings` or `observations`."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo

from fpt.adapters.base import ParsedListing
from fpt.core.models import CONDITION_GROUP
from fpt.store.bulk import rows_param
from fpt.store.slug import product_slug, slugify
from fpt.store.categorize import (
    apply_categories,
    category_for,
    fill_brands,
    stored_products,
    stored_variants,
)
from fpt.store.pipeline import PreparedListing

_EASTERN = ZoneInfo("America/New_York")


@dataclass
class Variant:
    """One listing of the page on its way into the database."""

    listing: ParsedListing
    existing_listing_id: int | None
    persisted_url: str
    prepared: PreparedListing = None
    variant_id: int = 0
    match_status: str = "auto_created"
    listing_id: int = 0
    # From the page's hint going in; the product's stored category after resolving.
    category: str = "other"


def _variant_row(v: Variant) -> dict:
    p, listing = v.prepared, v.listing
    return {
        "category": v.category, "model_key": p.model_key, "variant_key": p.variant_key,
        "label": listing.variant_label_raw or listing.title_raw,
        "product_name": listing.product_name or listing.title_raw or listing.variant_label_raw,
        "attributes": p.attributes_norm,
        "unit_count": listing.offers[0].unit_count if listing.offers else None,
        "gtin14": list(p.gtin14),
    }


def _match_barcodes(cur, variants: list[Variant], stored_listings: list[Variant]):
    """Splits off the listings a barcode already identifies (`auto_gtin`).
    Returns (stored matches, listings sharing a new variant, the rest)."""
    every = sorted({g for v in variants for g in v.prepared.gtin14})
    known: dict[str, int] = {}
    if every:
        cur.execute(
            "SELECT id, gtin14 FROM product_variants "
            "WHERE gtin14 && %s::char(14)[] AND merged_into_id IS NULL ORDER BY id DESC",
            (every,),
        )
        known = {g: variant_id for variant_id, gtins in cur.fetchall() for g in gtins}
    for v in stored_listings:
        known.update({g: v.variant_id for g in v.prepared.gtin14})
    matched, followers, rest = [], [], []
    first_seen: dict[str, Variant] = {}
    for v in variants:
        gtins = v.prepared.gtin14
        stored = next((known[g] for g in gtins if g in known), None)
        leader = next((first_seen[g] for g in gtins if g in first_seen), None)
        if stored is not None:
            v.variant_id, v.match_status = stored, "auto_gtin"
            matched.append(v)
        elif leader is not None:
            v.match_status = "auto_gtin"
            followers.append((v, leader))
        else:
            rest.append(v)
            first_seen.update({g: v for g in gtins})
    return matched, followers, rest


def _upsert_brands(cur, variants: list[Variant]) -> dict[str, int]:
    names: dict[str, str] = {}
    for v in variants:
        name = (v.prepared.brand_display or "Unknown").strip() or "Unknown"
        names.setdefault(slugify(name).replace("-", "_"), name)
    cur.execute(
        """
        INSERT INTO brands (name, name_key)
        SELECT name, name_key FROM jsonb_to_recordset(%s::jsonb) AS r(name text, name_key text)
        ON CONFLICT (name_key) DO UPDATE SET name = brands.name
        RETURNING name_key, id
        """,
        (rows_param([{"name": name, "name_key": key} for key, name in names.items()]),),
    )
    return dict(cur.fetchall())


def _brand_key(v: Variant) -> str:
    name = (v.prepared.brand_display or "Unknown").strip() or "Unknown"
    return slugify(name).replace("-", "_")


def _upsert_products(cur, keyed_names: dict[tuple, str]) -> dict[tuple, int]:
    """`keyed_names`: (brand_id, category, model_key) -> product name. A slug
    another product holds gets a random suffix (`get_or_create_product`)."""
    slugs = {key: product_slug(name, key[2]) for key, name in keyed_names.items()}
    cur.execute(
        "SELECT slug, brand_id, category, model_key FROM products WHERE slug = ANY(%s)",
        (list(slugs.values()),),
    )
    owners = {row[0]: tuple(row[1:]) for row in cur.fetchall()}
    rows = []
    for key, slug in slugs.items():
        candidate = slug
        while owners.setdefault(candidate, key) != key:
            candidate = f"{slug}-{secrets.token_hex(3)}"
        rows.append({"slug": candidate, "brand_id": key[0], "category": key[1],
                     "model_key": key[2], "name": keyed_names[key]})
    cur.execute(
        """
        INSERT INTO products (slug, brand_id, name, model_key, category, is_hidden, origin)
        SELECT slug, brand_id, name, model_key, category, category = 'apparel', 'auto_created'
        FROM jsonb_to_recordset(%s::jsonb)
          AS r(slug text, brand_id int, name text, model_key text, category text)
        ON CONFLICT (brand_id, category, model_key) DO UPDATE SET name = products.name
        RETURNING brand_id, category, model_key, id
        """,
        (rows_param(rows),),
    )
    return {tuple(row[:3]): row[3] for row in cur.fetchall()}


def _upsert_variants(cur, rows: list[dict]) -> dict[tuple[int, str], int]:
    cur.execute(
        """
        INSERT INTO product_variants (product_id, gtin14, attributes, variant_key, label, unit_count)
        SELECT product_id, gtin14, attributes, variant_key, label, unit_count
        FROM jsonb_to_recordset(%s::jsonb) AS r(product_id bigint, gtin14 char(14)[],
          attributes jsonb, variant_key text, label text, unit_count int)
        ON CONFLICT (product_id, variant_key) DO UPDATE SET label = product_variants.label
        RETURNING product_id, variant_key, id
        """,
        (rows_param(rows),),
    )
    return {(product_id, key): variant_id for product_id, key, variant_id in cur.fetchall()}


def _merge_barcodes(cur, gtins_by_variant: dict[int, set]) -> None:
    if not gtins_by_variant:
        return
    cur.execute(
        """
        UPDATE product_variants pv
        SET gtin14 = (SELECT array_agg(DISTINCT g) FROM unnest(pv.gtin14 || r.gtin14) AS g)
        FROM jsonb_to_recordset(%s::jsonb) AS r(id bigint, gtin14 char(14)[])
        WHERE pv.id = r.id
        """,
        (rows_param([{"id": i, "gtin14": sorted(g)} for i, g in gtins_by_variant.items()]),),
    )


def _create_variants(cur, variants: list[Variant]) -> None:
    """Sets `variant_id` on listings no barcode identifies, reusing the product
    their brand and model already have, whatever its category."""
    brand_ids = _upsert_brands(cur, variants)
    rows = [_variant_row(v) for v in variants]
    keys = [(brand_ids[_brand_key(v)], row["category"], row["model_key"])
            for v, row in zip(variants, rows)]
    wanted: dict[tuple, tuple] = {}  # (brand_id, model_key) -> one key and name
    for key, row in zip(keys, rows):
        held = wanted.get((key[0], key[2]))
        if held is None or (held[0][1] == "other" and key[1] != "other"):
            wanted[(key[0], key[2])] = (key, row["product_name"])
    names = dict(wanted.values())
    found = stored_products(cur, names)
    created = {key: name for key, name in names.items() if key not in found}
    if created:
        found.update(_upsert_products(cur, created))
    product_ids = {(key[0], key[2]): found[key] for key in names}
    unique: dict[tuple[int, str], dict] = {}
    for key, row in zip(keys, rows):
        row["product_id"] = product_ids[(key[0], key[2])]
        unique.setdefault((row["product_id"], row["variant_key"]), row)
    variant_ids = _upsert_variants(cur, list(unique.values()))
    for v, row in zip(variants, rows):
        v.variant_id = variant_ids[(row["product_id"], row["variant_key"])]


def resolve_variants(cur, retailer_id: int, variants: list[Variant], hint: str) -> None:
    """Sets `variant_id`, `match_status` and `category` on each. A listing
    already stored keeps its variant, so nothing new is created for it."""
    if not variants:
        return
    existing = stored_variants(cur, retailer_id, [v.listing.retailer_sku for v in variants])
    kept, unstored = [], []
    for v in variants:
        v.category = category_for(v.listing, hint)
        held = existing.get(v.listing.retailer_sku)
        if held:
            v.variant_id, v.match_status = held
            kept.append(v)
        else:
            unstored.append(v)
    matched, followers, rest = _match_barcodes(cur, unstored, kept)
    if rest:
        _create_variants(cur, rest)
    for v, leader in followers:
        v.variant_id = leader.variant_id
    gtins: dict[int, set] = {}
    for v in variants:
        if v.prepared.gtin14:
            gtins.setdefault(v.variant_id, set()).update(v.prepared.gtin14)
    _merge_barcodes(cur, gtins)
    fill_brands(cur, [(v.variant_id, v.prepared.brand_display) for v in variants])
    categories = apply_categories(cur, [(v.variant_id, v.category) for v in variants])
    for v in variants:
        v.category = categories[v.variant_id]


def upsert_listings(cur, retailer_id: int, variants: list[Variant]) -> None:
    """Sets `listing_id` on each (`upsert_listing`)."""
    if not variants:
        return
    rows = {}
    for v in variants:
        p, listing = v.prepared, v.listing
        rows[listing.retailer_sku] = {
            "retailer_sku": listing.retailer_sku,
            "retailer_product_code": listing.retailer_product_code, "url": v.persisted_url,
            "title_raw": listing.title_raw, "brand_raw": p.brand_display,
            "model_raw": listing.model_raw, "variant_label_raw": listing.variant_label_raw,
            "attributes_raw": {**listing.attributes_raw, **listing.meta_raw},
            "attributes_norm": p.attributes_norm, "variant_key_observed": p.variant_key,
            "gtin14": list(p.gtin14), "mpn_raw": listing.mpn_raw,
            "unit_count": listing.offers[0].unit_count if listing.offers else None,
            "variant_id": v.variant_id, "match_status": v.match_status,
            "image_url": listing.meta_raw.get("_shopify_image_url") or None,
        }
    cur.execute(
        """
        INSERT INTO listings (
          retailer_id, retailer_sku, retailer_product_code, url, title_raw, brand_raw, model_raw,
          variant_label_raw, attributes_raw, attributes_norm, variant_key_observed, gtin14,
          mpn_raw, unit_count, variant_id, match_status, image_url, last_seen_at
        )
        SELECT %s, retailer_sku, retailer_product_code, url, title_raw, brand_raw, model_raw,
          variant_label_raw, attributes_raw, attributes_norm, variant_key_observed, gtin14,
          mpn_raw, unit_count, variant_id, match_status,
          CASE WHEN image_url ~ '^https://' THEN image_url END, now()
        FROM jsonb_to_recordset(%s::jsonb) AS r(
          retailer_sku text, retailer_product_code text, url text, title_raw text, brand_raw text,
          model_raw text, variant_label_raw text, attributes_raw jsonb, attributes_norm jsonb,
          variant_key_observed text, gtin14 char(14)[], mpn_raw text, unit_count int,
          variant_id bigint, match_status text, image_url text)
        ON CONFLICT (retailer_id, retailer_sku) DO UPDATE SET
          url = EXCLUDED.url, title_raw = EXCLUDED.title_raw,
          brand_raw = COALESCE(EXCLUDED.brand_raw, listings.brand_raw),
          variant_label_raw = EXCLUDED.variant_label_raw,
          attributes_raw = EXCLUDED.attributes_raw, attributes_norm = EXCLUDED.attributes_norm,
          variant_key_observed = EXCLUDED.variant_key_observed, gtin14 = EXCLUDED.gtin14,
          unit_count = EXCLUDED.unit_count,
          image_url = COALESCE(EXCLUDED.image_url, listings.image_url),
          variant_id = COALESCE(listings.variant_id, EXCLUDED.variant_id),
          match_status = CASE WHEN listings.variant_id IS NULL THEN EXCLUDED.match_status
                              ELSE listings.match_status END,
          is_active = true, consecutive_absent = 0, last_seen_at = now()
        RETURNING retailer_sku, id
        """,
        (retailer_id, rows_param(list(rows.values()))),
    )
    ids = dict(cur.fetchall())
    for v in variants:
        v.listing_id = ids[v.listing.retailer_sku]


def upsert_offers(cur, retailer_id: int, variants: list[Variant]) -> list[int]:
    """Sellers then offers. Returns each variant's offer id, in order. A
    collection listing carries exactly one offer."""
    if not variants:
        return []
    sellers = {v.listing.offers[0].seller_key: v.listing.offers[0] for v in variants}
    cur.execute(
        """
        INSERT INTO sellers (retailer_id, seller_key, name, seller_type)
        SELECT %s, seller_key, name, seller_type
        FROM jsonb_to_recordset(%s::jsonb) AS r(seller_key text, name text, seller_type text)
        ON CONFLICT (retailer_id, seller_key) DO UPDATE SET seller_type = EXCLUDED.seller_type
        RETURNING seller_key, id
        """,
        (retailer_id, rows_param([
            {"seller_key": key, "name": o.seller_name, "seller_type": o.seller_type.value}
            for key, o in sellers.items()
        ])),
    )
    seller_ids = dict(cur.fetchall())
    rows = {}
    for v in variants:
        offer = v.listing.offers[0]
        rows[(v.listing_id, offer.offer_key)] = {
            "listing_id": v.listing_id, "seller_id": seller_ids[offer.seller_key],
            "offer_key": offer.offer_key, "condition": offer.condition.value,
            "condition_group": CONDITION_GROUP[offer.condition.value],
            "condition_raw": offer.condition_raw,
        }
    cur.execute(
        """
        INSERT INTO offers (listing_id, seller_id, offer_key, condition, condition_group,
                            condition_raw, last_seen_at)
        SELECT listing_id, seller_id, offer_key, condition, condition_group, condition_raw, now()
        FROM jsonb_to_recordset(%s::jsonb) AS r(listing_id bigint, seller_id bigint,
          offer_key text, condition text, condition_group text, condition_raw text)
        ON CONFLICT (listing_id, offer_key) DO UPDATE SET
          condition = EXCLUDED.condition, condition_group = EXCLUDED.condition_group,
          condition_raw = EXCLUDED.condition_raw, is_active = true, vanished_at = NULL,
          last_seen_at = now()
        RETURNING listing_id, offer_key, id
        """,
        (rows_param(list(rows.values())),),
    )
    ids = {(listing_id, key): offer_id for listing_id, key, offer_id in cur.fetchall()}
    return [ids[(v.listing_id, v.listing.offers[0].offer_key)] for v in variants]


def last_ok_observations(cur, offer_ids: list[int]) -> dict[int, tuple]:
    """offer id -> (price_cents, unit_count) of its latest OK observation."""
    if not offer_ids:
        return {}
    cur.execute(
        """
        SELECT q.id, last.price_cents, last.unit_count
        FROM unnest(%s::bigint[]) AS q(id)
        JOIN LATERAL (
          SELECT price_cents, unit_count FROM price_observations
          WHERE offer_id = q.id AND quality = 'OK' ORDER BY observed_at DESC LIMIT 1
        ) last ON true
        """,
        (offer_ids,),
    )
    return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def observations_of_fetch(cur, offer_ids: list[int], snapshot_ref: str) -> dict[int, int]:
    """Observations this same fetch already stored (a replay)."""
    if not offer_ids or not snapshot_ref:
        return {}
    cur.execute(
        "SELECT offer_id, id FROM price_observations WHERE offer_id = ANY(%s) AND snapshot_ref = %s",
        (offer_ids, snapshot_ref),
    )
    return dict(cur.fetchall())


def insert_observations(cur, rows: list[dict]) -> dict[int, int]:
    """One row per offer. Returns offer id -> observation id."""
    if not rows:
        return {}
    rows = [{**row, "observed_date_et": row["observed_at"].astimezone(_EASTERN).date()} for row in rows]
    cur.execute(
        """
        INSERT INTO price_observations (
          offer_id, crawl_task_id, task_kind, observed_at, observed_date_et, price_cents,
          shipping_cents, claimed_reference_cents, claimed_reference_kind, on_clearance,
          availability, stock_qty, stock_qty_is_floor, restock_date, unit_count,
          variant_key_observed, quality, quality_reasons, adapter_version, snapshot_ref, currency
        )
        SELECT offer_id, crawl_task_id, task_kind, observed_at, observed_date_et, price_cents,
          shipping_cents, claimed_reference_cents, claimed_reference_kind, on_clearance,
          availability, stock_qty, stock_qty_is_floor, restock_date, unit_count,
          variant_key_observed, quality, quality_reasons, adapter_version, snapshot_ref, 'USD'
        FROM jsonb_to_recordset(%s::jsonb) AS r(
          offer_id bigint, crawl_task_id bigint, task_kind text, observed_at timestamptz,
          observed_date_et date, price_cents int, shipping_cents int, claimed_reference_cents int,
          claimed_reference_kind text, on_clearance boolean, availability text, stock_qty int,
          stock_qty_is_floor boolean, restock_date date, unit_count int, variant_key_observed text,
          quality text, quality_reasons text[], adapter_version text, snapshot_ref text)
        RETURNING offer_id, id
        """,
        (rows_param(rows),),
    )
    return dict(cur.fetchall())
