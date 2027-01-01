"""Shared adapter for Shopify storefronts whose sale/clearance discovery and
per-product confirm data are read from Shopify's own public JSON endpoints
rather than scraped out of rendered HTML.

Backs three retailers added 2026-09-12 (see knowledge/research/fishing-
additional-retailers-2026-09-12.md): Fishing Online (fishingonline.com),
Discount Tackle (discounttackle.com), and Rod Locker (rodlocker.com --
American Legacy Fishing Co. now 301-redirects here and is treated as ONE
retailer, never tracked separately). All three run the same Shopify theme
family already seen in jandh.py, but unlike jandh (which scrapes an
embedded `ProductJson` `<script>` blob plus JSON-LD out of rendered HTML),
this shared adapter fetches two of Shopify's own machine-readable
endpoints directly -- verified live 2026-09-12 via <=3 polite,
robots.txt-allowed requests per host, >=10s apart, well under the 10-
request budget:

- DISCOVERY (CLEARANCE_LISTING): `GET /collections/<handle>/products.json`.
  The sale/clearance collection HANDLE differs per retailer and is NOT
  always "clearance" -- confirmed live: Fishing Online's real handle is
  `sale` (its own `/collections/clearance` is empty), Rod Locker's is also
  `sale` (same gotcha), Discount Tackle's is `clearance` (verified
  non-empty, active `SummerMegaSale`/`LaborDay2023` tags on returned
  products). Each retailer module below passes its own verified handle to
  this adapter's constructor -- never assume "clearance" is universal for
  a new Shopify retailer.

  Prices on this endpoint are decimal STRINGS (e.g. `"6.39"`), confirmed
  across all three hosts -- `fpt.core.money.parse_price_cents` (built for
  exactly this "$X.YY"/"X.YY" shape) is reused rather than re-implemented.
  Every variant carries its own price, was-price, availability and SKU, so
  the collection page yields one `ParsedListing` per variant and no product
  fetch is needed. It also yields one `DiscoveredItem` per product, used only
  for discovery bookkeeping (and to enroll a product whose variants could not
  be read). Pages are requested with `limit=250` until a short page.

- CONFIRM (PRODUCT): `GET /products/<handle>.js`. Returns one product's
  full variant list with `price`/`compare_at_price` as integer CENTS (a
  DIFFERENT shape than the collection endpoint above -- confirmed by
  fetching the same product/variant through both endpoints and comparing)
  and a per-variant `barcode` field always present in the response shape
  (verified 2026-09-12, all 3 hosts), unlike jandh.com's on-page
  `ProductJson`, which sometimes needs a JSON-LD fallback for barcodes.
  `.js` is not disallowed by any of the three hosts' robots.txt (only
  `/cart.js` and `/recommendations/products` are JS-endpoint disallows;
  the general `Allow: /` plus `Allow: /products/*` cover
  `/products/<handle>.js`). `build_request` derives this fetch URL from
  `task.url` (the canonical `/products/<handle>` page) by appending
  `.js` -- the tracked/enrolled URL stored elsewhere in the system stays
  the human-visible canonical product page for `allowed_hosts`/display
  purposes; only the outbound fetch target differs, and `parse()`
  recovers the canonical URL by stripping the same suffix back off
  `response.request.url` before building `ParsedListing.url`.

Unlike jandh (a deliberate reference-anchor-only exception --
`capabilities.exposes_claimed_reference=False`), all three retailers here
DO expose a `compare_at_price` on clearance-tagged variants (confirmed
live on every sampled product) -- `capabilities.exposes_claimed_reference
=True`, mapped to `ClaimedReferenceKind.COMPARE_AT`. A `compare_at_price`
equal to (not greater than) `price` is treated as "no claimed reference"
(observed live: some non-discounted variants on a sale collection page
carry an identical compare_at_price/price pair), never surfaced as a
false discount.
"""

from __future__ import annotations

import json
import re
from typing import Any, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fpt.adapters._shared import (
    find_barcodes,
    is_blocked,
    load_allowed_hosts,
    parse_pack_count,
    sanitize_offer_url,
)
from fpt.core import store_type
from fpt.core.models import (
    AdapterCapabilities,
    Availability,
    ClaimedReferenceKind,
    Condition,
    CrawlTask,
    DiscoveredItem,
    FetchRequest,
    FetchResponse,
    ParsedListing,
    ParsedOffer,
    ParseResult,
    PageType,
    ResponseOutcome,
    SellerType,
)
from fpt.core.money import parse_price_cents

# Sentinels for the two JSON shapes this adapter ever sees. Deliberately
# byte-substring checks (matching the rest of this package's `is_blocked`/
# `content_sentinels` convention) rather than a speculative json.loads --
# a truncated or block-page body should hit `is_blocked`/EMPTY/STRUCTURE_
# CHANGED via the normal parse path, not raise here.
_COLLECTION_SENTINELS: tuple[bytes, ...] = (b'"products":[', b'"products": [')
_PRODUCT_SENTINELS: tuple[bytes, ...] = (b'"variants":[', b'"variants": [')

PAGE_LIMIT = 250  # Shopify's maximum for products.json


def with_query(url: str, **params: int) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update({name: str(value) for name, value in params.items()})
    return urlunsplit(parts._replace(query=urlencode(query)))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _availability(raw: Any) -> Availability:
    """Only a real boolean counts. Anything else is unknown, never in stock."""
    if raw is True:
        return Availability.IN_STOCK
    if raw is False:
        return Availability.OUT_OF_STOCK
    return Availability.UNKNOWN


# A sale sticker or "no image" tile is not a photo of the product.
_NOT_A_PHOTO_RE = re.compile(
    r"(?:^|[_-])(?:badge|icon|logo|banner|placeholder|no[_-]?image|coming[_-]?soon|size[_-]?chart)"
    r"(?=[_.-]|$)"
)


def _image_url(product: dict[str, Any], variant: dict[str, Any]) -> str:
    """The variant's photo, else the product's, else "". Badge-like files are
    used only when there is nothing else."""
    images = product.get("images") if isinstance(product.get("images"), list) else []
    found: list[str] = []
    for image in (variant.get("featured_image"), product.get("featured_image"), *images):
        src = image.get("src") if isinstance(image, dict) else image
        if isinstance(src, str) and src:
            src = f"https:{src}" if src.startswith("//") else src
            if src.startswith("https://"):
                found.append(src)
    photos = [
        src for src in found
        if not _NOT_A_PHOTO_RE.search(urlsplit(src).path.rsplit("/", 1)[-1].lower())
    ]
    return (photos or found or [""])[0]


def _variant_listings(
    product: dict[str, Any],
    *,
    product_url: str,
    seller_key: str,
    seller_name: str,
    to_cents,
    on_clearance_page: bool,
) -> list[ParsedListing]:
    """One listing per variant of one Shopify product, from either JSON shape
    (`to_cents` reads that shape's prices). A variant without an id has no
    stable identity and is left out."""
    title_raw = str(product.get("title") or "")
    brand_raw = _text(product.get("vendor")) or None
    product_id = product.get("id")
    product_code = str(product_id) if product_id is not None else None
    product_type = _text(product.get("product_type") or product.get("type"))
    tags = _tags(product)
    option_names = _option_names(product)
    variants = [v for v in (product.get("variants") or []) if isinstance(v, dict)]

    listings: list[ParsedListing] = []
    for variant in variants:
        if variant.get("id") is None:
            continue
        variant_id = str(variant["id"])
        sku = _text(variant.get("sku"))
        price_cents = to_cents(variant.get("price"))
        compare_cents = to_cents(variant.get("compare_at_price"))
        claimed_cents = (
            compare_cents
            if price_cents is not None and compare_cents is not None and compare_cents > price_cents
            else None
        )
        variant_title = _text(variant.get("public_title") or variant.get("title"))
        if variant_title == "Default Title":
            variant_title = ""
        meta = {
            "_shopify_variant_id": variant_id,
            "_shopify_sku": sku,
            "_shopify_product_type": product_type,
            "_store_type": "" if product_type else store_type.from_tags(tags),
            "_store_lure": "1" if store_type.is_lure(tags) else "",
            "_shopify_image_url": _image_url(product, variant),
            "_shopify_single_variant": "1" if len(variants) == 1 else "",
        }
        offer = ParsedOffer(
            offer_key=f"{seller_key}|{Condition.NEW.value}",
            condition=Condition.NEW,
            condition_raw=None,
            seller_key=seller_key,
            seller_name=seller_name,
            seller_type=SellerType.FIRST_PARTY,
            price_cents=price_cents,
            shipping_cents=None,
            claimed_reference_cents=claimed_cents,
            claimed_reference_kind=ClaimedReferenceKind.COMPARE_AT if claimed_cents is not None else None,
            # A sale collection's prices are never a "regular price" sample.
            on_clearance=on_clearance_page or claimed_cents is not None,
            availability=_availability(variant.get("available")),
            stock_qty=None,
            stock_qty_is_floor=False,
            restock_date=None,
            unit_count=parse_pack_count(variant_title) or parse_pack_count(title_raw),
        )
        listings.append(
            ParsedListing(
                retailer_sku=sku or variant_id,
                retailer_product_code=product_code,
                url=product_url,
                title_raw=title_raw,
                brand_raw=brand_raw,
                model_raw=None,
                variant_label_raw=variant_title,
                attributes_raw=_attributes_from_options(option_names, variant),
                gtin_raw=find_barcodes(variant),
                mpn_raw=None,
                offers=(offer,),
                source="api_json",
                product_name=title_raw or None,
                meta_raw={name: value for name, value in meta.items() if value},
            )
        )
    return listings


def parse_collection_variants(
    body: bytes,
    *,
    seller_key: str,
    seller_name: str,
    canonical_host: str,
    allowed_hosts: frozenset[str],
) -> list[ParsedListing]:
    """Every variant on a collection page that
    `parse_collection_products_json` already accepted."""
    listings: list[ParsedListing] = []
    for product in json.loads(body)["products"]:
        if not isinstance(product, dict) or not _text(product.get("handle")):
            continue
        url = sanitize_offer_url(
            f"https://{canonical_host}/products/{product['handle']}", allowed_hosts=allowed_hosts
        )
        if url:
            listings.extend(_variant_listings(
                product, product_url=url, seller_key=seller_key, seller_name=seller_name,
                to_cents=_price_string_to_cents, on_clearance_page=True,
            ))
    return listings


def _price_string_to_cents(raw: Any) -> int | None:
    """Collection endpoint prices: decimal strings, e.g. "6.39"."""
    if raw is None:
        return None
    return parse_price_cents(str(raw))


def _cents_field_to_int(raw: Any) -> int | None:
    """Confirm endpoint prices: already integer cents, e.g. 639. Never
    guesses -- a non-numeric or missing value is None, matching the
    adapter contract ("a missing price is None, not 0")."""
    if isinstance(raw, bool):  # bool is an int subclass; exclude explicitly
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, float):
        return int(raw) if raw > 0 else None
    return None


def parse_collection_products_json(
    body: bytes,
    *,
    category_hint: str,
    canonical_host: str,
    allowed_hosts: frozenset[str],
) -> list[DiscoveredItem] | None:
    """Parse a `/collections/<handle>/products.json` response into
    discovery rows. Returns None on a body that cannot be interpreted as
    this endpoint's JSON shape at all (caller maps that to STRUCTURE_
    CHANGED); returns an empty list for a validly-shaped but empty
    collection (a legitimate "nothing on sale right now" state, mapped to
    outcome OK with zero discovered items).
    """
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    products = payload.get("products")
    if not isinstance(products, list):
        return None

    discovered: list[DiscoveredItem] = []
    for product in products:
        if not isinstance(product, dict):
            continue
        handle = product.get("handle")
        if not isinstance(handle, str) or not handle:
            continue
        variants = [v for v in (product.get("variants") or []) if isinstance(v, dict)]
        priced: list[tuple[int, int | None, bool]] = []
        for variant in variants:
            price_cents = _price_string_to_cents(variant.get("price"))
            if price_cents is None:
                continue
            compare_cents = _price_string_to_cents(variant.get("compare_at_price"))
            priced.append((price_cents, compare_cents, bool(variant.get("available"))))
        if not priced:
            continue

        # Representative price for this grid row: cheapest AVAILABLE
        # variant when any exist, else cheapest overall -- confirming the
        # real per-variant price/availability happens on the product page.
        available_priced = [p for p in priced if p[2]] or priced
        price_cents, compare_cents, _ = min(available_priced, key=lambda p: p[0])
        price_is_range = len({p[0] for p in priced}) > 1

        claimed_cents = (
            compare_cents if compare_cents is not None and compare_cents > price_cents else None
        )
        claimed_kind = ClaimedReferenceKind.COMPARE_AT if claimed_cents is not None else None

        # Built from our own domain literal (canonical_host, a constructor
        # constant), but the handle is still untrusted page content --
        # route through the same sanitizing guard rather than assuming
        # string interpolation alone is safe (H1), matching jandh.py.
        candidate_url = f"https://{canonical_host}/products/{handle}"
        url = sanitize_offer_url(candidate_url, allowed_hosts=allowed_hosts)
        if not url:
            continue

        product_id = product.get("id")
        discovered.append(
            DiscoveredItem(
                product_url=url,
                retailer_product_code=str(product_id) if product_id is not None else None,
                title_raw=str(product.get("title") or ""),
                price_cents=price_cents,
                price_is_range=price_is_range,
                claimed_reference_cents=claimed_cents,
                claimed_reference_kind=claimed_kind,
                condition_hint=None,
                category_hint=category_hint,
            )
        )
    return discovered


def _tags(product: dict[str, Any]) -> list[str]:
    """A list on the product page, one comma-separated string on some stores."""
    raw = product.get("tags")
    if isinstance(raw, str):
        raw = raw.split(",")
    return [t.strip() for t in raw if isinstance(t, str)] if isinstance(raw, list) else []


def _option_names(product: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for option in product.get("options") or []:
        if isinstance(option, dict) and isinstance(option.get("name"), str):
            names.append(option["name"])
    return names


def _attributes_from_options(option_names: Sequence[str], variant: dict[str, Any]) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for i, name in enumerate(option_names, start=1):
        value = variant.get(f"option{i}")
        if value:
            attrs[name.lower()] = value
    return attrs


def parse_product_js(
    body: bytes,
    *,
    product_url: str,
    seller_key: str,
    seller_name: str,
) -> list[ParsedListing] | None:
    """Parse a `/products/<handle>.js` response into one `ParsedListing`
    per variant. Returns None when the body cannot be interpreted as this
    endpoint's JSON shape at all, or has no variants -- caller maps that
    to STRUCTURE_CHANGED/EMPTY."""
    try:
        product = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(product, dict):
        return None
    if not any(isinstance(v, dict) for v in (product.get("variants") or [])):
        return None
    return _variant_listings(
        product, product_url=product_url, seller_key=seller_key, seller_name=seller_name,
        to_cents=_cents_field_to_int, on_clearance_page=False,
    )


class ShopifyCollectionAdapter:
    """RetailerAdapter for a Shopify storefront read via its own public
    JSON endpoints. One instance per retailer -- see fishingonline.py,
    discounttackle.py, rodlocker.py for the thin per-retailer modules that
    construct this with their own slug/name/base_url/sale collection
    handle."""

    adapter_version = "2"
    # Listing pages carry per-variant data, so grid rows are never ingested.
    reads_variants = True

    def __init__(
        self,
        *,
        slug: str,
        name: str,
        base_url: str,
        sale_collection_handle: str,
    ) -> None:
        self.slug = slug
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.sale_collection_handle = sale_collection_handle
        self.canonical_host = (urlsplit(self.base_url).hostname or "").lower()
        # H1: allowed hosts for this retailer's listing/discovered-item
        # URLs, loaded once at construction time -- config/retailers.yaml
        # is a static file checked into the image, not something that
        # changes mid-process (matches academy.py/jandh.py's module-level
        # load; here it's per-instance since slug varies by retailer).
        self.allowed_hosts = load_allowed_hosts(slug)
        self.capabilities = AdapterCapabilities(
            adapter_kind="page_scraper",
            page_types=frozenset({PageType.PRODUCT, PageType.CLEARANCE_LISTING}),
            structured_source="api_json",
            exposes_gtin=True,
            exposes_stock_qty=False,
            exposes_claimed_reference=True,
            exposes_used_offers=False,
            exposes_multiple_sellers=False,
            requires_js=False,
        )

    def discovery_url(self) -> str:
        """The `/collections/<handle>/products.json` URL this retailer's
        `discovery_pages` row should point at (used by the seed migration
        and available here so it is never hand-typed twice)."""
        return f"{self.base_url}/collections/{self.sale_collection_handle}/products.json"

    def build_request(self, task: CrawlTask) -> FetchRequest:
        url = task.url
        if task.page_type == PageType.CLEARANCE_LISTING:
            url = with_query(url, limit=PAGE_LIMIT)
        if task.page_type == PageType.PRODUCT:
            # See module docstring: the tracked/enrolled URL is the
            # canonical human-visible product page; the actual fetch goes
            # to Shopify's own `.js` variant of that same URL.
            url = f"{task.url.rstrip('/')}.js"
        return FetchRequest(
            task_id=task.id,
            page_type=task.page_type,
            url=url,
            params=dict(task.params),
            render_js=False,
        )

    def content_sentinels(self, page_type: PageType) -> Sequence[bytes]:
        if page_type == PageType.CLEARANCE_LISTING:
            return _COLLECTION_SENTINELS
        return _PRODUCT_SENTINELS

    def parse(self, response: FetchResponse) -> ParseResult:
        try:
            return self._parse(response)
        except Exception as exc:  # noqa: BLE001 - parse() must never raise
            return ParseResult(
                outcome=ResponseOutcome.STRUCTURE_CHANGED,
                listings=(),
                discovered=(),
                next_page_url=None,
                warnings=(f"unhandled_parse_error:{exc.__class__.__name__}",),
                block_signature=None,
            )

    def _parse(self, response: FetchResponse) -> ParseResult:
        body = response.body

        block_sig = is_blocked(body)
        if block_sig is not None:
            return ParseResult(
                outcome=ResponseOutcome.BLOCKED,
                listings=(),
                discovered=(),
                next_page_url=None,
                warnings=(),
                block_signature=block_sig,
            )

        if response.status == 404:
            return ParseResult(
                outcome=ResponseOutcome.NOT_FOUND,
                listings=(),
                discovered=(),
                next_page_url=None,
                warnings=(),
                block_signature=None,
            )

        page_type = response.request.page_type
        sentinels = self.content_sentinels(page_type)
        has_sentinel = any(sentinel in body for sentinel in sentinels)
        if not has_sentinel:
            stripped = body.strip()
            outcome = ResponseOutcome.EMPTY if not stripped else ResponseOutcome.STRUCTURE_CHANGED
            return ParseResult(
                outcome=outcome,
                listings=(),
                discovered=(),
                next_page_url=None,
                warnings=("no recognizable content sentinels found on page",),
                block_signature=None,
            )

        if page_type == PageType.CLEARANCE_LISTING:
            category_hint = response.request.params.get("category_hint", "other")
            discovered = parse_collection_products_json(
                body,
                category_hint=category_hint,
                canonical_host=self.canonical_host,
                allowed_hosts=self.allowed_hosts,
            )
            if discovered is None:
                return ParseResult(
                    outcome=ResponseOutcome.STRUCTURE_CHANGED,
                    listings=(),
                    discovered=(),
                    next_page_url=None,
                    warnings=("products.json sentinel found but body was not the expected shape",),
                    block_signature=None,
                )
            request_url = response.request.url
            next_url = None
            if len(json.loads(body)["products"]) >= PAGE_LIMIT:
                page = dict(parse_qsl(urlsplit(request_url).query)).get("page", "1")
                next_url = with_query(request_url, page=int(page) + 1, limit=PAGE_LIMIT)
            return ParseResult(
                outcome=ResponseOutcome.OK,
                listings=tuple(parse_collection_variants(
                    body, seller_key=self.slug, seller_name=self.name,
                    canonical_host=self.canonical_host, allowed_hosts=self.allowed_hosts,
                )),
                discovered=tuple(discovered),
                next_page_url=next_url,
                warnings=(),
                block_signature=None,
            )

        # PRODUCT (confirm) page: response.request.url is the `.js`
        # fetch target built in build_request; recover the canonical
        # product page URL by stripping that same suffix back off before
        # it is ever persisted/published (H1) -- see module docstring.
        fetched_url = response.final_url or response.request.url
        canonical_url = fetched_url[: -len(".js")] if fetched_url.endswith(".js") else fetched_url
        product_url = sanitize_offer_url(canonical_url, allowed_hosts=self.allowed_hosts) or ""

        listings = parse_product_js(
            body,
            product_url=product_url,
            seller_key=self.slug,
            seller_name=self.name,
        )
        if not listings:
            outcome = (
                ResponseOutcome.STRUCTURE_CHANGED if listings is None else ResponseOutcome.EMPTY
            )
            return ParseResult(
                outcome=outcome,
                listings=(),
                discovered=(),
                next_page_url=None,
                warnings=("product .js sentinel found but yielded no listings",),
                block_signature=None,
            )
        return ParseResult(
            outcome=ResponseOutcome.OK,
            listings=tuple(listings),
            discovered=(),
            next_page_url=None,
            warnings=(),
            block_signature=None,
        )
