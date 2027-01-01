"""Orchestrates one export run: query -> build -> validate -> write
versioned -> integrity gate -> promote. Wired to `fpt export` in
fpt/cli.py.

Scope note on the integrity gate: the architecture doc (3.4) describes five
gate conditions. Two are implemented: schema validation, and a check that the
feed has not dropped deals the database says are live. Stale stores do not
block, so that expired deals drop off the page while crawls are failing; meta
carries each store's stale flag instead. The size-swing and discount-drift
gates need the previous export's counts/deals for comparison; `read_latest`
lets a future pass add them by reading back `latest/meta.json` and
`latest/deals.json` before promoting -- deliberately left as a follow-up,
flagged in HANDOFF, rather than half-implemented against data this task
doesn't have a reliable source for yet.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import psycopg

from fpt.export import build, queries
from fpt.export.storage import Storage
from fpt.export.validate import (
    ExportValidationError,
    deal_errors,
    offer_errors,
    safe_image_url,
    validate_deals_feed,
    validate_meta,
    validate_product,
)

logger = logging.getLogger(__name__)

# Deals under the main threshold, kept out of deals.json. Their products get the
# same products/<slug>.json files as the main tier's.
SECOND_TIER_FILE = "deals-30-49.json"

# Below this share of the fresh ACTIVE deals, the feed is treated as broken.
MIN_PUBLISHED_SHARE = 0.5

# One bad row is dropped and the rest published. Above this share of the deals
# or of the offers (and more than one row) the fault is systematic, so the last
# good export is left in place. Bad rows seen singly are well under 1%; a store
# whose addresses all changed is far above 5% unless it is very small.
MAX_DROPPED_SHARE = 0.05

# The slug becomes a file name and an object key. A file name is at most 255
# bytes, and the local write adds ".json.tmp"; new slugs are far shorter.
MAX_SLUG_LENGTH = 200
_FILE_SAFE_SLUG_RE = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._-]{{0,{MAX_SLUG_LENGTH - 1}}}")


@dataclass
class ExportOutcome:
    export_id: str
    promoted: bool
    gate_failures: list[str] = field(default_factory=list)
    counts: dict | None = None
    files_written: list[str] = field(default_factory=list)
    dropped: dict | None = None


@dataclass
class _Drops:
    """What was left out of the public files as unsafe or malformed."""

    deals: int = 0
    products: int = 0
    offers: int = 0
    images: int = 0
    deals_seen: int = 0
    offers_seen: int = 0

    def counts(self) -> dict[str, int]:
        return {"deals": self.deals, "products": self.products, "offers": self.offers, "images": self.images}

    def image(self, item: dict) -> None:
        url = item.get("image_url")
        if url is not None and safe_image_url(item["retailer_slug"], url) is None:
            item["image_url"] = None
            self.images += 1


def _dumps(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=False) + "\n").encode("utf-8")


def build_export_documents(conn: "psycopg.Connection", *, generated_at: datetime) -> tuple[dict, dict, dict[str, dict]]:
    """meta.json, deals.json and the product files. See `_build_documents`."""
    meta, deals_feed, _second_feed, products_json = _build_documents(
        conn, generated_at=generated_at, drops=_Drops()
    )
    return meta, deals_feed, products_json


def _safe_deals(rows: list[dict], drops: _Drops) -> list[tuple[dict, dict]]:
    """(row, published deal) for every row that may be published."""
    kept = []
    for row in rows:
        drops.deals_seen += 1
        try:
            deal = build.build_deal(row)
        except (ValueError, TypeError) as exc:
            errors = [type(exc).__name__]
        else:
            drops.image(deal)
            errors = deal_errors(deal)
        if errors:
            drops.deals += 1
            # The reason itself can quote the bad address, so it is not logged.
            logger.warning("export.deal_dropped deal=%s store=%s", row["deal_id"], row["retailer_slug"])
            continue
        kept.append((row, deal))
    return kept


def _safe_product(inputs: build.ProductBuildInputs, drops: _Drops) -> dict | None:
    """The product file without unsafe offers, or None if it cannot be published."""
    if not _FILE_SAFE_SLUG_RE.fullmatch(inputs.product_slug):
        drops.products += 1
        logger.warning("export.product_dropped product=%r error=UnwritableSlug", inputs.product_slug[:80])
        return None
    try:
        doc = build.build_product(inputs)
        for variant in doc["variants"]:
            offers = []
            for offer in variant["offers"]:
                drops.offers_seen += 1
                drops.image(offer)
                if offer_errors(offer):
                    drops.offers += 1
                    logger.warning(
                        "export.offer_dropped product=%s store=%s", doc["slug"], offer["retailer_slug"]
                    )
                    continue
                offers.append(offer)
            variant["offers"] = offers
        validate_product(doc)
    except (ValueError, TypeError) as exc:  # ExportValidationError is a ValueError
        drops.products += 1
        logger.warning("export.product_dropped product=%s error=%s", inputs.product_slug, type(exc).__name__)
        return None
    return doc


def _feed(kept: list[tuple[dict, dict]], *, generated_at: datetime) -> dict:
    feed = build.build_deals_feed([], generated_at=generated_at)
    feed["deals"] = [deal for _row, deal in kept]
    validate_deals_feed(feed)
    return feed


def _build_documents(
    conn: "psycopg.Connection", *, generated_at: datetime, drops: _Drops
) -> tuple[dict, dict, dict, dict[str, dict]]:
    """Runs every query and builds meta.json / deals.json / deals-30-49.json /
    products/<slug>.json as in-memory dicts. An unsafe or malformed deal, offer,
    photo or product is left out and counted in `drops`; `ExportValidationError`
    means a whole document is bad and nothing may be published."""
    main = _safe_deals(queries.fetch_active_deal_rows(conn, now=generated_at), drops)
    second = _safe_deals(queries.fetch_active_deal_rows(conn, now=generated_at, second_tier=True), drops)

    product_slugs = build.product_slugs_from_deals([row for row, _deal in main + second])
    variant_rows = queries.fetch_products_with_variants(conn, product_slugs)
    products_by_slug = build.group_variant_rows_by_product(variant_rows)
    variant_ids = [v["variant_id"] for v in variant_rows]

    offer_rows = queries.fetch_variant_offers(conn, variant_ids, stale_hours=build.STALE_AFTER_HOURS)
    history_rows = queries.fetch_variant_history(conn, variant_ids)
    offers_by_variant = build.group_rows_by_variant(offer_rows)
    history_by_variant = build.group_rows_by_variant(history_rows)

    products_json: dict[str, dict] = {}
    for slug, inputs in products_by_slug.items():
        inputs.offers_by_variant = offers_by_variant
        inputs.history_by_variant = history_by_variant
        doc = _safe_product(inputs, drops)
        if doc is not None:
            products_json[slug] = doc

    # A deal card links to its product page, so the two go together.
    for tier in (main, second):
        listed = [(row, deal) for row, deal in tier if row["product_slug"] in products_json]
        drops.deals += len(tier) - len(listed)
        tier[:] = listed
    deals_feed = _feed(main, generated_at=generated_at)
    second_feed = _feed(second, generated_at=generated_at)

    retailer_rows = queries.fetch_retailer_rows(conn)
    offers_tracked = queries.fetch_active_offer_count(conn)
    counts = build.counts_from_deals(
        [row for row, _deal in main], product_count=len(products_json), offers_tracked=offers_tracked
    )
    export_id = build.build_export_id(generated_at=generated_at)
    meta = build.build_meta(retailer_rows=retailer_rows, counts=counts, generated_at=generated_at, export_id=export_id)
    validate_meta(meta)

    if any(drops.counts().values()):
        logger.warning("export.dropped %s", " ".join(f"{k}={n}" for k, n in drops.counts().items()))
    return meta, deals_feed, second_feed, products_json


def _drop_gate_failures(drops: _Drops, *, published: int) -> list[str]:
    failures = [
        f"{dropped} of {seen} {what} dropped as unsafe or malformed"
        for what, dropped, seen in (
            ("deals", drops.deals, drops.deals_seen),
            ("offers", drops.offers, drops.offers_seen),
        )
        if dropped > max(1, seen * MAX_DROPPED_SHARE)
    ]
    if drops.deals and not published:
        failures.append(f"every deal was dropped ({drops.deals}): the feed would be empty")
    return failures


def _history_gate_failures(products_json: dict[str, dict]) -> list[str]:
    """Every current offer comes from an observation inside the history window,
    so offers with no history anywhere mean the history query is broken."""
    variants = [v for doc in products_json.values() for v in doc["variants"]]
    if any(v["offers"] for v in variants) and not any(v["history"] for v in variants):
        return ["product files hold offers but no price history at all"]
    return []


def _integrity_gate_failures(deals_feed: dict, *, fresh_active_count: int) -> list[str]:
    """An empty feed is published when it is genuinely empty. It is refused,
    like a feed missing most deals, when the database holds fresh ACTIVE deals
    the export query did not return."""
    published = sum(1 for deal in deals_feed["deals"] if deal["lane"] != "USED")
    if published < fresh_active_count * MIN_PUBLISHED_SHARE:
        return [
            f"feed holds {published} of {fresh_active_count} fresh ACTIVE deals: "
            "the export query is dropping rows"
        ]
    return []


def run_export(
    conn: "psycopg.Connection",
    storage: Storage,
    *,
    now: datetime | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> ExportOutcome:
    generated_at = now or datetime.now(timezone.utc)

    drops = _Drops()
    try:
        meta, deals_feed, second_feed, products_json = _build_documents(
            conn, generated_at=generated_at, drops=drops
        )
    except ExportValidationError as exc:
        return ExportOutcome(export_id="", promoted=False, gate_failures=[str(exc)])

    files: dict[str, bytes] = {
        "meta.json": _dumps(meta),
        "deals.json": _dumps(deals_feed),
        SECOND_TIER_FILE: _dumps(second_feed),
    }
    for slug, doc in products_json.items():
        files[f"products/{slug}.json"] = _dumps(doc)

    export_id = meta["export_id"]

    if dry_run:
        return ExportOutcome(
            export_id=export_id, promoted=False, counts=meta["counts"], files_written=[],
            dropped=drops.counts(),
        )

    storage.write_versioned(export_id, files)

    gate_failures = [] if force else _integrity_gate_failures(
        deals_feed,
        fresh_active_count=queries.fetch_fresh_active_deal_count(conn, now=generated_at),
    ) + _history_gate_failures(products_json) + _drop_gate_failures(
        drops, published=len(deals_feed["deals"]) + len(second_feed["deals"])
    )
    if gate_failures:
        return ExportOutcome(
            export_id=export_id,
            promoted=False,
            gate_failures=gate_failures,
            counts=meta["counts"],
            files_written=list(files.keys()),
            dropped=drops.counts(),
        )

    storage.promote(export_id, files)
    return ExportOutcome(
        export_id=export_id,
        promoted=True,
        counts=meta["counts"],
        files_written=list(files.keys()),
        dropped=drops.counts(),
    )
