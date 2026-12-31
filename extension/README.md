# Fishing Deal Capture (personal-use browser extension)

Chrome/Brave MV3 extension. Records the price on a product page **you are already looking at**
in your own browser, for retailers the tracker deliberately does not auto-scrape (their
robots.txt disallows the product-data endpoints for our identified crawler UA) or that require
JS rendering. A human viewing a page is not our scraper, so this respects each site's robots.txt
where automated fetching would not — see
`knowledge/architecture/fishing-price-tracker-mvp-architecture.md` section 1, driver #1, and
`db/migrations/020_page_captures.up.sql` for why a capture is a **claim**, never a confirmed
observation.

## Install (unpacked, for personal use)

1. `chrome://extensions` (or `brave://extensions`) → enable **Developer mode**.
2. **Load unpacked** → select this `extension/` directory.
3. Open the extension's **Options** page (right-click the toolbar icon → Options, or via
   `chrome://extensions`) and set:
   - **Ingest endpoint URL** — default `http://localhost:8787/v1/captures`, matching
     `fpt/capture/server.py`'s default bind address/port.
   - **Bearer token** — only needed if you set `FPT_CAPTURE_TOKEN` when running the server.
4. Start the ingest server: `python -m fpt.capture.server` (from `apps/fishing-price-tracker/`,
   with `DATABASE_URL` set).
5. Visit a supported clearance page (below) or a Scheels or Academy product page, and
   the content script captures it automatically; the toolbar badge turns green (✓) on success or
   red (!) on failure.

## Store clearance pages

These stores block our crawler, and we do not get around blocks. Instead, **you** open a
clearance page in your own browser and the extension records the cards already on screen. It never clicks, scrolls, loads more, paginates, navigates or fetches a store
page. Keep it that way.

- A card is saved only if it has a readable current price and a higher was-price. Ranges and
  "price in cart" cards are skipped.
- Items are sent one at a time, about 2 seconds apart, because the server allows 30 a minute. A
  76-card page takes under 3 minutes. Leave the browser open; reload the page to resend.
- Badge: a number is the count still to send, `✓` all saved, `0` nothing readable (the layout may
  have changed), `!` something failed. Hover the icon for the counts.

### Stores and pages

**Only Tackle Warehouse's selectors come from a real saved page (taken before the block). The
other 12 are UNVERIFIED guesses.** To confirm one, open its page, save it (Ctrl+S) and compare it
with the store's entry in `lib/site-configs.js`. A badge of `0` means the guess was wrong or the
cards had not loaded when the page was read.

| `store_slug` | Page to open | Status |
|---|---|---|
| `tackle_warehouse` | https://www.tacklewarehouse.com/catpage-CLEARRODSPP.html | pre-block fixture |
| `academy` | https://www.academy.com/c/academy-clearance/outdoors-clearance--1/fishing-clearance-items | unverified |
| `dicks` | https://www.dickssportinggoods.com/f/clearance-fishing | unverified |
| `basspro` | https://www.basspro.com/l/bargain-cave-fishing-sale-and-clearance | unverified |
| `cabelas` | https://www.cabelas.com/l/bargain-cave-fishing-reels-sale-and-clearance | unverified |
| `scheels` | https://www.scheels.com/c/fishing/sale | unverified |
| `west_marine` | https://www.westmarine.com/clearance-fishing/ | unverified |
| `rei` | https://www.rei.com/c/fishing-gear/f/scd-deals | unverified, URL inferred |
| `llbean` | https://www.llbean.com/llb/shop/502035?page=fishing-gear-on-sale | unverified |
| `defender` | https://defender.com/en_us/deals-fishing | unverified |
| `big5` | https://www.big5sportinggoods.com/store/browse/fishing-and-hunting/fishing/_/N-adw | unverified, no clearance-only page |
| `sierra` | https://www.sierra.com/fishing~d~3018/clearance~1/ | unverified |
| `public_lands` | https://www.publiclands.com/f/fishing-sale | unverified |

### Payload fields for the backend

Each card is one ordinary `POST /v1/captures`. The server keeps `raw` and drops unknown
top-level fields, so the markers are inside `raw`:

| Field | Value |
|---|---|
| `raw.source` | `"listing_capture"` |
| `raw.store_slug` | the slug above; it must match `fpt/private_lane/stores.py` |
| `raw.listing_url` | the clearance page viewed, without query string |
| `raw.was_price_label` | `"msrp"` (price carries an asterisk) or `"was"`. Either way it is the store's claim |
| `raw.price_source` | `"dom"` or `"jsonld"` |
| `raw.image_url`, `raw.retailer_product_code`, `raw.brand`, `raw.category_label`, `raw.flag_label` | when the card has them |

**Routing rule for the backend:** rows with `raw.source = "listing_capture"`, and any row whose
`host` belongs to one of these stores, belong in a private, labelled lane and must stay **off the
public feed**. `raw` is client-supplied, so check the server-derived `host` too.

## Permission model (least privilege)

| Permission | Why |
|---|---|
| `storage` | Save the endpoint URL/token you set in Options (`chrome.storage.sync`). |
| `host_permissions`: the stores above | The only sites the content script runs on: the clearance paths in `content_scripts.matches`, plus `/p/` product pages on Scheels and Academy (Chrome ignores the path in a host permission). Adding a retailer means adding a host permission AND a `content_scripts.matches` entry, because both must change together (see `manifest.json`). |
| `host_permissions`: `localhost`/`127.0.0.1` | So the background service worker (not the page) can reach your local ingest server. |

No `activeTab`, no `tabs`, no `<all_urls>`, no `webRequest`, no `cookies`. The content script
cannot run on any page outside the configured `matches` patterns.

## Privacy

- **No analytics, no telemetry, no third-party network calls.** The only network request this
  extension ever makes is the single POST to *your own* configured endpoint.
- **No PII.** The extractor only reads product name/price/condition/URL already published in the
  page's own `schema.org/Product` JSON-LD (the same data the retailer serves to Google), plus one
  small DOM read for a variant label (on listing pages: the visible product cards) (e.g. "7'6\" Medium, Fast") via a per-site CSS selector. It
  never reads cookies, form fields, account/session data, or anything the retailer hasn't already
  put in the page for search engines to see.
- **No page-context network exposure.** The POST is made by the background service worker, not
  the content script running in the retailer's page — the retailer's own page script can never
  observe, intercept, or forge the request. See `background.js`'s module docstring.

## How it works

```
content-script.js  --(extracted candidate, via chrome.runtime.sendMessage)-->  background.js
                                                                                      |
                                                                                      v
                                                                        POST <endpoint>/v1/captures
                                                                        (fpt/capture/server.py)
```

1. `lib/extractor.js` — pure, DOM-independent extraction: parses the page's own
   `schema.org/Product` JSON-LD for title/price/condition, plus a per-site regex
   (`lib/site-configs.js`) for the "was"/strikethrough price schema.org has no field for.
2. `content-script.js`: runs only on the configured pages, adds a best-effort DOM read
   for the variant label, and hands the result to the background worker. It never makes a network
   call itself.
3. `background.js` — the only network-capable part of the extension. Reads your saved
   endpoint/token from `chrome.storage.sync` and POSTs the capture.
4. `options.html`/`options.js` — lets you point the extension at a different host/port or set a
   bearer token, without touching code.

## Adding a new retailer

1. Add a `listing(...)` entry to `lib/site-configs.js` (the keys are documented at the top).
2. Add its clearance path to `manifest.json`'s `host_permissions` AND
   `content_scripts[0].matches`.
3. Add the store to `fpt/private_lane/stores.py` (same slug), and a fixture
   `tests/fixtures/_browser_capture/listing_<slug>.html`.
4. Reload the unpacked extension.

No changes to `lib/extractor.js`, `content-script.js`, or `background.js` are needed.

## Testing

`lib/extractor.js`'s pure functions are exercised by
`apps/fishing-price-tracker/tests/test_extension_extractor.py`, which shells out to `node` against
hand-written HTML fixtures in `tests/fixtures/_browser_capture/` (kept separate from the unrelated
`tests/fixtures/_capture/` directory, which holds raw scraper-research response captures for other
adapters). No live requests are made to any retailer as part of testing. The Tackle Warehouse listing fixture is
`tw_clearance_listing.html`, and `run_background.js` exercises the send queue with `chrome` and
`fetch` stubbed.
The other stores' configs are exercised by `tests/test_extension_listing_stores.py`.
