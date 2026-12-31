/**
 * Small per-site extraction hints, keyed by hostname. Everything in the
 * extractor that ISN'T covered here (title, current price, condition)
 * comes from generic schema.org Product JSON-LD (lib/extractor.js) --
 * these entries only add what JSON-LD typically can't express: the
 * "was"/list price shown as a strikethrough on the page, and (as a
 * documented, untested-here fallback) a CSS selector for the DOM-based
 * variant label when the content script can't rely on JSON-LD alone.
 *
 * Adding a new retailer is meant to be config, not code: add an entry
 * here, no changes to extractor.js or content-script.js required, per
 * the architecture doc's "retailers plug in as config" philosophy
 * (fishing-price-tracker-mvp-architecture.md section 1, driver #1) --
 * applied here to the personal-capture path, not the scraper adapters.
 *
 * `wasPriceRegex` is matched against the raw page HTML (see
 * extractor.js's extractWasPriceFromHtml) -- capture group 1 must be the
 * price text (e.g. "$129.99" or "129.99"). Keep these narrow and
 * specific to the known markup rather than generic "any struck-through
 * dollar amount" patterns, to avoid picking up an unrelated
 * cross-sell/upsell price elsewhere on the page.
 *
 * CLEARANCE LISTINGS: adding a store is one `listing` entry here plus its two manifest.json
 * lines. content-script.js and extractor.js read these keys:
 *   storeSlug      must equal the backend's slug (fpt/private_lane/stores.py), or it is rejected
 *   clearanceUrl   the page to open; the first thing to re-check when nothing is captured
 *   pathRegex      which pathnames are read (keep in step with manifest.json's matches)
 *   card, link, name, price, was          required selectors; all but `card` are within a card
 *   wasContainer   optional wrapper around `was`, cut out before `price` is looked for
 *   image          optional, defaults to "img"
 *   variant, flag, brand                  optional selectors
 *   codeAttr, brandAttr, categoryAttr     optional attributes on the card element
 * Selectors are a CSS subset (tag, .class, [attr], [attr="v"], ^=, *=, comma alternatives, no
 * spaces): see parseSelector() in extractor.js.
 *
 * `variantSelector` is a CSS selector the content script queries live
 * against `document` (browser-only, not exercised by the Node-based
 * extractor tests) -- see content-script.js's `readVariantLabel()`.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.FPTSiteConfigs = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // ---------------------------------------------------------------------------------------------
  // UNVERIFIED entries: nobody has saved a current page from that store. The URL came from web
  // search results (or is inferred, where it says so) and the selectors are guesses from typical
  // markup. A wrong selector captures nothing (badge "0"). To confirm one, the owner opens
  // `clearanceUrl`, saves the page, and checks the listed thing against it.
  // ---------------------------------------------------------------------------------------------

  // Salesforce Commerce Cloud's stock product tile.
  var SFCC_TILE = {
    card: "div.product-tile",
    link: 'a[href*="/p/"]',
    name: ".pdp-link",
    price: ".sales",
    wasContainer: ".strike-through",
    was: ".value",
    codeAttr: "data-pid",
  };
  // Bass Pro and Cabela's share a platform, as do Dick's and Public Lands.
  var BASS_PRO_GROUP_TILE = {
    card: '[data-testid="product-card"]',
    link: 'a[href*="/p/"]',
    name: '[data-testid="product-title"]',
    price: '[data-testid="sale-price"]',
    was: '[data-testid="list-price"]',
  };
  var DICKS_GROUP_TILE = {
    card: "div.product-card",
    link: 'a[href*="/p/"]',
    name: ".product-title",
    price: ".price-sale",
    was: ".price-original",
  };

  function listing(storeSlug, clearanceUrl, pathRegex, selectors) {
    return Object.assign({ storeSlug: storeSlug, clearanceUrl: clearanceUrl, pathRegex: pathRegex }, selectors);
  }

  // UNVERIFIED. Confirm: defender.com still uses /en_us/deals-fishing, and the price selectors.
  var DEFENDER = {
    retailerHint: "Defender",
    listing: listing(
      "defender",
      "https://defender.com/en_us/deals-fishing",
      /^\/en_us\/deals-[a-z-]*(fishing|kayak|paddl)[a-z-]*\/?$/,
      {
        card: ".product-item",
        link: "a.product-item-link",
        name: ".product-item-link",
        price: ".price",
        wasContainer: ".old-price",
        was: ".price",
      }
    ),
  };

  var SITE_CONFIGS = {
    // UNVERIFIED listing. Confirm: the fishing sale/clearance URL and the tile/price selectors.
    "www.scheels.com": {
      retailerHint: "Scheels",
      productPathRegex: /^\/p\//,
      // Scheels (Salesforce Commerce Cloud) product pages render the former price inside a
      // "strike-through"-styled price element next to the sale price, e.g.
      // <span class="strike-through-price">$129.99</span>. See knowledge/research/
      // fishing-gear-price-tracker-scrape-feasibility-2026-09-12.md: Scheels product-data
      // endpoints are robots.txt-disallowed for our own crawler, which is exactly why this
      // capture path exists for it.
      wasPriceRegex: /class="[^"]*strike-through-price[^"]*"[^>]*>\s*\$?\(?([\d,]+\.\d{2})\)?/i,
      variantSelector: '[data-testid="pdp-selected-variant-label"]',
      listing: listing(
        "scheels",
        "https://www.scheels.com/c/fishing/sale",
        /^\/c\/[a-z0-9-]*(fish|tackle|kayak|paddl)[a-z0-9-]*\/(sale|clearance)\/?$/,
        SFCC_TILE
      ),
    },
    // UNVERIFIED listing. Confirm: the card and price selectors (the clearance URL is in search
    // results and our research notes).
    "www.academy.com": {
      // Product pages: Academy's JSON-LD carries ONLY the current price (see architecture doc's
      // adapter matrix, "Claimed ref: No" for academy), so there is deliberately no
      // wasPriceRegex here (see tests/test_extension_extractor.py).
      retailerHint: "Academy Sports + Outdoors",
      productPathRegex: /^\/p\//,
      listing: listing(
        "academy",
        "https://www.academy.com/c/academy-clearance/outdoors-clearance--1/fishing-clearance-items",
        /^\/c\/academy-clearance(\/[a-z0-9-]+)*\/[a-z0-9-]*(fish|reel|kayak|paddl)[a-z0-9-]*(\/[a-z0-9-]+)*\/?$/,
        {
          card: '[data-auid="product-card"]',
          link: 'a[href*="/p/"]',
          name: '[data-auid="product-title"]',
          price: '[data-auid="nowPrice"]',
          was: '[data-auid="wasPrice"]',
        }
      ),
    },
    "www.tacklewarehouse.com": {
      // Listing pages only (human-viewed; the store blocks automated access). Structure taken
      // from the pre-block fixtures in tests/fixtures/tackle_warehouse/, so re-check it against a
      // fresh owner-saved page.
      retailerHint: "Tackle Warehouse",
      listing: listing(
        "tackle_warehouse",
        "https://www.tacklewarehouse.com/catpage-CLEARRODSPP.html",
        // Used pages are excluded.
        /^\/catpage-CLEAR[A-Za-z0-9_-]*\.html$/,
        {
          card: "div.cattable-wrap-cell",
          link: ".cattable-wrap-cell-info",
          name: ".cattable-wrap-cell-info-name",
          price: ".cattable-wrap-cell-info-price",
          // schema.org has no was-price field, so this one always comes from the DOM.
          wasContainer: ".cattable-wrap-cell-info-price-msrp",
          was: ".is-crossout",
          variant: ".cattable-wrap-cell-info-sub",
          flag: ".cattable-wrap-cell-info-flag",
          codeAttr: "data-code",
          brandAttr: "data-gtm_impression_brand",
          categoryAttr: "data-gtm_impression_category",
        }
      ),
    },
    // UNVERIFIED. Confirm: /f/clearance-fishing is still the URL, and the card/price selectors.
    "www.dickssportinggoods.com": {
      retailerHint: "Dick's Sporting Goods",
      listing: listing(
        "dicks",
        "https://www.dickssportinggoods.com/f/clearance-fishing",
        /^\/f\/clearance-(fishing|kayak|paddl)[a-z0-9-]*\/?$/,
        DICKS_GROUP_TILE
      ),
    },
    // UNVERIFIED. Confirm: the Bargain Cave URL, the card/price selectors, and that the club
    // price is not what `price` picks up.
    "www.basspro.com": {
      retailerHint: "Bass Pro Shops",
      listing: listing(
        "basspro",
        "https://www.basspro.com/l/bargain-cave-fishing-sale-and-clearance",
        /^\/l\/bargain-cave-[a-z0-9-]*(fish|tackle|reel|lure|kayak|paddl|boat)[a-z0-9-]*sale-and-clearance\/?$/,
        BASS_PRO_GROUP_TILE
      ),
    },
    // UNVERIFIED. Confirm: as Bass Pro (the reels Bargain Cave URL was in search results).
    "www.cabelas.com": {
      retailerHint: "Cabela's",
      listing: listing(
        "cabelas",
        "https://www.cabelas.com/l/bargain-cave-fishing-reels-sale-and-clearance",
        /^\/l\/bargain-cave-[a-z0-9-]*(fish|tackle|reel|lure|kayak|paddl|boat)[a-z0-9-]*sale-and-clearance\/?$/,
        BASS_PRO_GROUP_TILE
      ),
    },
    // UNVERIFIED. Confirm: /clearance-fishing/ is still the URL, and the tile/price selectors.
    "www.westmarine.com": {
      retailerHint: "West Marine",
      listing: listing(
        "west_marine",
        "https://www.westmarine.com/clearance-fishing/",
        /^\/clearance-[a-z0-9-]*(fishing|kayak|paddl)[a-z0-9-]*\/?$/,
        SFCC_TILE
      ),
    },
    // UNVERIFIED. Confirm: the URL (INFERRED from a brand page ending /f/scd-deals) and the
    // card/price selectors.
    "www.rei.com": {
      retailerHint: "REI",
      listing: listing(
        "rei",
        "https://www.rei.com/c/fishing-gear/f/scd-deals",
        /^(\/b\/[a-z0-9-]+)?\/c\/[a-z0-9-]*(fish|kayak|paddl)[a-z0-9-]*\/f\/scd-deals\/?$/,
        {
          card: 'li[data-ui="product-card"]',
          link: 'a[href*="/product/"]',
          name: '[data-ui="product-title"]',
          price: '[data-ui="sale-price"]',
          was: '[data-ui="full-price"]',
        }
      ),
    },
    // UNVERIFIED. Confirm: page 502035 is still "Fishing Gear on Sale", and the selectors.
    "www.llbean.com": {
      retailerHint: "L.L.Bean",
      listing: listing(
        "llbean",
        "https://www.llbean.com/llb/shop/502035?page=fishing-gear-on-sale",
        /^\/llb\/shop\/502035\/?$/,
        {
          card: "div.product-tile",
          link: 'a[href*="/llb/shop/"]',
          name: ".product-name",
          price: ".price-sale",
          was: ".price-was",
        }
      ),
    },
    "defender.com": DEFENDER,
    "www.defender.com": DEFENDER,
    // UNVERIFIED. Confirm: there is no clearance-only URL, this is the fishing category, which
    // marks some items "Clearance". Check that those cards show a was-price at all; without one
    // nothing is saved. Also the card/price selectors.
    "www.big5sportinggoods.com": {
      retailerHint: "Big 5 Sporting Goods",
      listing: listing(
        "big5",
        "https://www.big5sportinggoods.com/store/browse/fishing-and-hunting/fishing/_/N-adw",
        /^\/store\/browse\/fishing-and-hunting\/fishing(\/[a-z0-9-]+)*\/_\/N-[A-Za-z0-9]+$/,
        {
          card: "div.product-tile",
          link: 'a[href*="/store/details/"]',
          name: ".product-title",
          price: ".sale-price",
          was: ".regular-price",
        }
      ),
    },
    // UNVERIFIED. Confirm: the clearance~1 URL, and the selectors. Sierra's struck price is a
    // "compare at" figure, not a former Sierra price.
    "www.sierra.com": {
      retailerHint: "Sierra",
      listing: listing(
        "sierra",
        "https://www.sierra.com/fishing~d~3018/clearance~1/",
        /^(?=.*(fish|kayak|paddl))\/(.+\/)?clearance~1\//,
        {
          card: "div.productThumbnailContainer",
          link: "a[href]",
          name: ".productTitle",
          price: ".ourPrice",
          was: ".retailPrice",
        }
      ),
    },
    // UNVERIFIED. Confirm: /f/fishing-sale is still the URL, and the card/price selectors.
    "www.publiclands.com": {
      retailerHint: "Public Lands",
      listing: listing(
        "public_lands",
        "https://www.publiclands.com/f/fishing-sale",
        /^\/f\/(fishing|kayak|paddl)[a-z0-9-]*(sale|clearance)\/?$/,
        DICKS_GROUP_TILE
      ),
    },
  };

  function getSiteConfig(hostname) {
    if (!hostname) return null;
    return SITE_CONFIGS[hostname.toLowerCase()] || null;
  }

  return {
    SITE_CONFIGS: SITE_CONFIGS,
    getSiteConfig: getSiteConfig,
  };
});
