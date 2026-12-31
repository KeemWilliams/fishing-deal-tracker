/**
 * Pure extraction logic for the fishing-price-tracker capture extension.
 *
 * Deliberately dependency-free and DOM-independent so it can run both
 * inside a browser content script (where `html` is
 * `document.documentElement.outerHTML`) and inside a plain Node process
 * for unit testing (see tests/test_capture_validate.py's sibling test,
 * tests/test_extension_extractor.py, which shells out to `node`).
 *
 * Two extraction layers, tried in order:
 *   1. Schema.org Product JSON-LD (`<script type="application/ld+json">`)
 *      -- the most reliable signal, and what modern e-commerce platforms
 *      (Salesforce Commerce Cloud, Shopify, etc.) already emit for SEO.
 *      This is a plain string/regex scan, NOT a DOM query, so it works
 *      identically in the browser and in this test harness.
 *   2. A per-site "was"/strikethrough-price regex fallback
 *      (see site-configs.js) for retailers whose JSON-LD Product block
 *      doesn't carry a former/list price (schema.org has no standard
 *      field for "was" price on a simple Offer).
 *
 * What this module does NOT do: arbitrary DOM traversal (querySelector
 * etc.) for title/current-price. That lives in content-script.js as a
 * documented, browser-only fallback for pages with no JSON-LD Product
 * block at all -- it cannot be unit-tested here without a real DOM/jsdom,
 * which this project does not depend on. See the ingest task's HANDOFF,
 * "Areas of uncertainty".
 *
 * UMD-ish wrapper: CommonJS export for Node (tests, `require`), and a
 * `self.FPTExtractor` global for the browser content-script <script> tag
 * (classic script, not a module -- MV3 content_scripts don't need ESM for
 * this).
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.FPTExtractor = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var JSON_LD_SCRIPT_RE = /<script[^>]*type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi;

  var CONDITION_ITEM_AVAILABILITY_MAP = {
    newcondition: "NEW",
    usedcondition: "USED_UNGRADED",
    refurbishedcondition: "REFURBISHED",
    damagedcondition: "USED_ACCEPTABLE",
  };

  /**
   * "$1,299.00" / "1299.00" / "$64.97" / "64" -> integer cents.
   * Returns null (never 0, never NaN) when the text has no discernible
   * numeric price -- callers must treat null as "unknown", not "free".
   */
  function normalizePriceToCents(value) {
    if (value === null || value === undefined) return null;
    if (typeof value === "number") {
      if (!isFinite(value) || value <= 0) return null;
      return Math.round(value * 100);
    }
    if (typeof value !== "string") return null;
    var match = value.replace(/,/g, "").match(/(\d+(?:\.\d{1,2})?)/);
    if (!match) return null;
    var num = parseFloat(match[1]);
    if (!isFinite(num) || num <= 0) return null;
    return Math.round(num * 100);
  }

  function mapSchemaItemCondition(itemCondition) {
    if (typeof itemCondition !== "string") return null;
    var key = itemCondition
      .toLowerCase()
      .replace("https://schema.org/", "")
      .replace("http://schema.org/", "");
    return CONDITION_ITEM_AVAILABILITY_MAP[key] || null;
  }

  /**
   * Parses every JSON-LD <script> block in `html` and returns the ones
   * that look like a schema.org Product. Malformed JSON in one block
   * never aborts the others -- each block is parsed independently and
   * failures are silently skipped (a page with a broken analytics JSON-LD
   * block elsewhere must not break product extraction).
   */
  function extractJsonLdProducts(html) {
    if (typeof html !== "string" || !html) return [];
    var products = [];
    var match;
    JSON_LD_SCRIPT_RE.lastIndex = 0;
    while ((match = JSON_LD_SCRIPT_RE.exec(html)) !== null) {
      var raw = match[1];
      var parsed;
      try {
        parsed = JSON.parse(raw);
      } catch (err) {
        continue;
      }
      var candidates = Array.isArray(parsed) ? parsed : [parsed];
      for (var i = 0; i < candidates.length; i++) {
        var node = candidates[i];
        if (node && node["@type"] === "Product") {
          products.push(node);
        }
      }
    }
    return products;
  }

  function firstOffer(product) {
    if (!product || !product.offers) return null;
    if (Array.isArray(product.offers)) return product.offers[0] || null;
    return product.offers;
  }

  /**
   * Turns a schema.org Product node into the same shape the ingest
   * endpoint expects (see fpt/capture/validate.py). Returns null when the
   * node has no usable price -- a Product block with no price is not a
   * capture candidate, not a $0 one.
   */
  function productToCapture(product, pageUrl) {
    var offer = firstOffer(product);
    if (!offer) return null;

    var priceCents = normalizePriceToCents(offer.price);
    if (priceCents === null) return null;

    var condition = mapSchemaItemCondition(offer.itemCondition);
    var productUrl = (offer.url || product["@id"] || product.url || pageUrl || "").toString();

    return {
      product_url: productUrl,
      title_raw: typeof product.name === "string" ? product.name : "",
      current_price_cents: priceCents,
      currency: typeof offer.priceCurrency === "string" ? offer.priceCurrency : "USD",
      condition: condition || undefined,
      raw: { source: "jsonld", sku: product.sku || null, brand: (product.brand && product.brand.name) || null },
    };
  }

  /**
   * Best-effort "was"/list price from raw HTML using a per-site regex
   * (see site-configs.js). This is intentionally narrow: one capture
   * group, first match wins, no price math -- a false negative (missing
   * was-price) is always safe, a false positive is guarded by the
   * ingest endpoint's own `was_price > current_price` check
   * (fpt/capture/validate.py silently drops a nonsensical was-price
   * rather than trusting it).
   */
  function extractWasPriceFromHtml(html, wasPriceRegex) {
    if (typeof html !== "string" || !html || !wasPriceRegex) return null;
    var match = html.match(wasPriceRegex);
    if (!match || !match[1]) return null;
    return normalizePriceToCents(match[1]);
  }

  /**
   * Top-level entry point. `html` is the full page HTML (or
   * document.documentElement.outerHTML in the browser). `options.pageUrl`
   * is the current tab URL (JSON-LD often omits it). `options.siteConfig`
   * is one entry from site-configs.js (may be undefined for an
   * unconfigured host -- JSON-LD-only extraction still works).
   *
   * Returns a capture payload object ready to POST to
   * `POST /v1/captures`, or null if nothing extractable was found.
   */
  function extractFromHtml(html, options) {
    options = options || {};
    var products = extractJsonLdProducts(html);
    if (products.length === 0) return null;

    var capture = null;
    for (var i = 0; i < products.length; i++) {
      capture = productToCapture(products[i], options.pageUrl);
      if (capture) break;
    }
    if (!capture) return null;

    if (options.siteConfig && options.siteConfig.wasPriceRegex) {
      var wasPriceCents = extractWasPriceFromHtml(html, options.siteConfig.wasPriceRegex);
      if (wasPriceCents !== null) {
        capture.was_price_cents = wasPriceCents;
      }
    }

    if (!capture.product_url && options.pageUrl) {
      capture.product_url = options.pageUrl;
    }

    return capture;
  }

  // ---------------------------------------------------------------------------------------------
  // Listing pages (many products on one page). Still string-only: no DOM, no network.
  // ---------------------------------------------------------------------------------------------

  // Quote-aware: an attribute value may contain ">" (product names in data-* attributes).
  var ATTRS = "((?:[^>\"']|\"[^\"]*\"|'[^']*')*)";
  // One plain price and nothing else. "$4.99 - $9.99" or "See price in cart" do not match.
  var STRICT_PRICE_RE = /^\$\s*(\d{1,3}(?:,\d{3})+|\d+)(\.\d{2})?\s*\*?$/;

  function decodeEntities(text) {
    var named = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };
    return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, function (whole, code) {
      if (code.charAt(0) !== "#") {
        return Object.prototype.hasOwnProperty.call(named, code) ? named[code] : whole;
      }
      var hex = code.charAt(1).toLowerCase() === "x";
      var point = parseInt(code.slice(hex ? 2 : 1), hex ? 16 : 10);
      return point > 0 && point <= 0x10ffff ? String.fromCodePoint(point) : whole;
    });
  }

  function textOf(html) {
    return decodeEntities(String(html).replace(/<[^>]*>/g, "")).replace(/\s+/g, " ").trim();
  }

  var ATTR_RE = /([^\s"'=<>\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  var VOID_TAGS = /^(area|base|br|col|embed|hr|img|input|link|meta|source|track|wbr)$/i;
  var SELECTOR_PART_RE = /\.([\w-]+)|\[([\w-]+)(?:([\^*]?=)(?:"([^"]*)"|'([^']*)'))?\]/g;

  function parseAttrs(attrs) {
    var map = Object.create(null);
    var match;
    ATTR_RE.lastIndex = 0;
    while ((match = ATTR_RE.exec(attrs)) !== null) {
      var name = match[1].toLowerCase();
      if (name in map) continue;
      var value = match[2] !== undefined ? match[2] : match[3] !== undefined ? match[3] : match[4];
      map[name] = value === undefined ? "" : decodeEntities(value);
    }
    return map;
  }

  function attr(attrs, name) {
    var map = parseAttrs(attrs);
    var key = String(name).toLowerCase();
    return key in map ? map[key] : null;
  }

  /**
   * The CSS subset the site configs may use, so one string works for both `querySelectorAll` and
   * this string reader: `tag`, `.class`, `[attr]`, `[attr="v"]`, `[attr^="v"]`, `[attr*="v"]`,
   * combined (`div.tile[data-pid]`), and comma-separated alternatives. No spaces or combinators:
   * it throws, rather than quietly matching something else.
   */
  function parseSelector(selector) {
    return String(selector).split(",").map(function (text) {
      var rest = text.trim();
      var tag = rest.match(/^[a-zA-Z][\w-]*/);
      var parsed = { tag: tag ? tag[0].toLowerCase() : null, classes: [], attrs: [] };
      if (tag) rest = rest.slice(tag[0].length);
      var leftover = rest.replace(SELECTOR_PART_RE, function (whole, cls, name, op, dq, sq) {
        if (cls) parsed.classes.push(cls);
        else parsed.attrs.push({ name: name.toLowerCase(), op: op || null, value: dq !== undefined ? dq : sq });
        return "";
      });
      if (leftover || (!tag && !rest)) throw new Error("unsupported selector: " + selector);
      return parsed;
    });
  }

  function matchesSelector(tag, attrs, alternatives) {
    var map = null;
    return alternatives.some(function (want) {
      if (want.tag && want.tag !== tag.toLowerCase()) return false;
      if (!want.classes.length && !want.attrs.length) return true;
      map = map || parseAttrs(attrs);
      var classes = (map["class"] || "").split(/\s+/);
      if (!want.classes.every(function (name) { return classes.indexOf(name) !== -1; })) return false;
      return want.attrs.every(function (test) {
        if (!(test.name in map)) return false;
        if (!test.op) return true;
        if (test.op === "=") return map[test.name] === test.value;
        var at = map[test.name].indexOf(test.value);
        return test.op === "^=" ? at === 0 : at !== -1;
      });
    });
  }

  /** Every non-nested element matching `selector`, with its inner HTML. */
  function findAll(html, selector) {
    if (!selector) return [];
    var want = parseSelector(selector);
    var found = [];
    var openRe = new RegExp("<([a-zA-Z][a-zA-Z0-9-]*)(?![a-zA-Z0-9-])" + ATTRS + ">", "g");
    var open;
    while ((open = openRe.exec(html)) !== null) {
      if (!matchesSelector(open[1], open[2], want)) continue;

      if (VOID_TAGS.test(open[1]) || /\/\s*$/.test(open[2])) {
        found.push({ tag: open[1], attrs: open[2], inner: "", outer: open[0] });
        continue;
      }
      var sameTagRe = new RegExp("<(/?)" + open[1] + "(?![a-zA-Z0-9-])" + ATTRS + ">", "gi");
      sameTagRe.lastIndex = openRe.lastIndex;
      var depth = 1;
      var tag;
      while (depth > 0 && (tag = sameTagRe.exec(html)) !== null) {
        depth += tag[1] ? -1 : 1;
      }
      if (depth !== 0) continue; // unbalanced markup: skip rather than read into a neighbour
      found.push({
        tag: open[1],
        attrs: open[2],
        inner: html.slice(openRe.lastIndex, tag.index),
        outer: html.slice(open.index, sameTagRe.lastIndex),
      });
      openRe.lastIndex = sameTagRe.lastIndex;
    }
    return found;
  }

  function only(html, selector) {
    var found = findAll(html, selector);
    return found.length === 1 ? found[0] : null;
  }

  // Words a store may put next to a price inside the same element. Anything else (a range,
  // "from", a member price, "see price in cart") still makes the price unreadable.
  var PRICE_LABEL_RE = /^(?:(?:price reduced from|regular price|original price|current price|old price|sale price|list price|our price|compare at|comp\. at|clearance|regular|original|sale|price|msrp|was|now|reg\.?|orig\.?)\s*:?\s*)+/i;

  /** The one price an element shows, in cents, or null. */
  function priceFrom(innerHtml) {
    var text = textOf(innerHtml).replace(PRICE_LABEL_RE, "").replace(/(\$\s*[\d,]+(?:\.\d{2})?)\s+to$/i, "$1");
    var match = text.match(STRICT_PRICE_RE);
    if (!match) return null;
    // Cents drawn as a separate superscript would read as a price 100 times too high, so a
    // number without a decimal point must be written in one piece.
    if (!match[2] && innerHtml.replace(/,/g, "").indexOf(match[1].replace(/,/g, "")) === -1) return null;
    return normalizePriceToCents(text);
  }

  /** Absolute https URL, or null. TW links carry a stray trailing "%0D"; strip it. */
  function cleanUrl(href, baseUrl) {
    if (typeof href !== "string" || !href.trim()) return null;
    try {
      var url = new URL(href.trim().replace(/(%0d|%0a)+$/i, ""), baseUrl);
      if (url.protocol !== "https:") return null;
      url.username = "";
      url.password = "";
      url.hash = "";
      url.search = "";
      return url.href;
    } catch (err) {
      return null;
    }
  }

  /** Product nodes from JSON-LD, including ones nested in @graph or an ItemList. */
  function collectListingProducts(html) {
    var products = [];
    function walk(node, depth) {
      if (!node || typeof node !== "object" || depth > 6) return;
      if (Array.isArray(node)) {
        node.forEach(function (child) {
          walk(child, depth + 1);
        });
        return;
      }
      if (node["@type"] === "Product") products.push(node);
      walk(node["@graph"], depth + 1);
      walk(node.itemListElement, depth + 1);
      walk(node.item, depth + 1);
    }
    var match;
    JSON_LD_SCRIPT_RE.lastIndex = 0;
    while ((match = JSON_LD_SCRIPT_RE.exec(html)) !== null) {
      try {
        walk(JSON.parse(match[1]), 0);
      } catch (err) {
        continue;
      }
    }
    return products;
  }

  function findProduct(products, url, code, pageUrl) {
    for (var i = 0; i < products.length; i++) {
      var offer = firstOffer(products[i]);
      var productUrl = cleanUrl(products[i].url || (offer && offer.url), pageUrl);
      if ((url && productUrl === url) || (code && products[i].sku === code)) return products[i];
    }
    return null;
  }

  function cardToCapture(card, products, listing, pageUrl) {
    var code = listing.codeAttr ? attr(card.attrs, listing.codeAttr) : null;
    var link = findAll(card.inner, listing.link)[0];
    var url = link ? cleanUrl(attr(link.attrs, "href"), pageUrl) : null;
    var product = findProduct(products, url, code, pageUrl);
    var offer = product ? firstOffer(product) : null;
    if (!url && product) url = cleanUrl(product.url || (offer && offer.url), pageUrl);
    // A card must link back to the store being viewed.
    if (!url || new URL(url).hostname !== new URL(pageUrl).hostname) return null;

    var nameEl = only(card.inner, listing.name);
    var title = product && typeof product.name === "string" ? product.name.trim() : "";
    if (!title && nameEl) title = textOf(nameEl.inner);
    if (!title) return null;

    // Both prices must be what is on screen. The was-price block may sit inside the price block,
    // so cut it out before looking for the current price. JSON-LD supplies the current price only
    // when the card has no price element at all; an unreadable one (a range) skips the card.
    var wasBox = only(card.inner, listing.wasContainer || listing.was);
    var wasEl = wasBox && listing.wasContainer ? only(wasBox.inner, listing.was) : wasBox;
    var wasCents = wasEl ? priceFrom(wasEl.inner) : null;

    var priceEls = findAll(wasBox ? card.inner.replace(wasBox.outer, "") : card.inner, listing.price);
    var priceCents = null;
    var priceSource = "dom";
    if (priceEls.length === 1) {
      priceCents = priceFrom(priceEls[0].inner);
    } else if (priceEls.length === 0 && offer) {
      priceCents = normalizePriceToCents(offer.price);
      priceSource = "jsonld";
    }

    if (priceCents === null || wasCents === null || wasCents <= priceCents) return null;

    var img = findAll(card.inner, listing.image || "img")[0];
    var imageUrl = null;
    if (img) {
      imageUrl = cleanImageUrl(attr(img.attrs, "data-src"), pageUrl) || cleanImageUrl(attr(img.attrs, "src"), pageUrl);
    }
    if (!imageUrl && product) {
      var image = Array.isArray(product.image) ? product.image[0] : product.image;
      imageUrl = cleanImageUrl(image, pageUrl);
    }

    var variantEl = only(card.inner, listing.variant);
    var flagEl = only(card.inner, listing.flag);
    var brandEl = only(card.inner, listing.brand);
    var brand =
      (product && product.brand && product.brand.name) ||
      (listing.brandAttr && attr(card.attrs, listing.brandAttr)) ||
      (brandEl && textOf(brandEl.inner));

    // Everything the backend needs to route this row lives in `raw`: the ingest server stores
    // `raw` and drops unknown top-level fields. String values only, empty ones omitted.
    var raw = {
      source: "listing_capture",
      store_slug: listing.storeSlug,
      listing_url: cleanUrl(pageUrl, pageUrl),
      price_source: priceSource,
      was_price_label: /\*\s*$|\bmsrp\b/i.test(textOf(wasBox.inner)) ? "msrp" : "was",
    };
    var optional = {
      retailer_product_code: code,
      image_url: imageUrl,
      flag_label: flagEl ? textOf(flagEl.inner) : null,
      brand: typeof brand === "string" ? brand.replace(/^g\//, "") : null,
      category_label: listing.categoryAttr ? attr(card.attrs, listing.categoryAttr) : null,
    };
    Object.keys(optional).forEach(function (key) {
      if (optional[key]) raw[key] = String(optional[key]);
    });

    var capture = {
      product_url: url,
      title_raw: title,
      current_price_cents: priceCents,
      was_price_cents: wasCents,
      currency: offer && typeof offer.priceCurrency === "string" ? offer.priceCurrency : "USD",
      raw: raw,
    };
    var variant = variantEl ? textOf(variantEl.inner) : "";
    if (variant) capture.variant_label_raw = variant;
    if (/^used\b/i.test(title)) capture.condition = "USED_UNGRADED";
    return capture;
  }

  /** Images may be on a CDN host, so only the scheme is checked and the query is kept. */
  function cleanImageUrl(src, baseUrl) {
    if (typeof src !== "string" || !src.trim()) return null;
    try {
      var url = new URL(src.trim(), baseUrl);
      return url.protocol === "https:" ? url.href : null;
    } catch (err) {
      return null;
    }
  }

  /**
   * Every product card on a listing page -> array of capture payloads (possibly empty). A card
   * without a readable current price AND a higher was-price is left out, never guessed.
   */
  function extractListingFromHtml(html, options) {
    var listing = options && options.siteConfig && options.siteConfig.listing;
    if (typeof html !== "string" || !listing || !options.pageUrl) return [];

    // Templates and comments can hold card-shaped markup that is not on screen.
    var visible = html.replace(/<!--[\s\S]*?-->|<(script|template|noscript)\b[\s\S]*?<\/\1>/gi, "");
    var products = collectListingProducts(html);

    var seen = Object.create(null);
    var captures = [];
    findAll(visible, listing.card).forEach(function (card) {
      var capture = cardToCapture(card, products, listing, options.pageUrl);
      if (!capture) return;
      var key = [capture.product_url, capture.variant_label_raw || "", capture.current_price_cents].join("|");
      if (seen[key]) return;
      seen[key] = true;
      captures.push(capture);
    });
    return captures;
  }

  return {
    extractListingFromHtml: extractListingFromHtml,
    normalizePriceToCents: normalizePriceToCents,
    mapSchemaItemCondition: mapSchemaItemCondition,
    extractJsonLdProducts: extractJsonLdProducts,
    productToCapture: productToCapture,
    extractWasPriceFromHtml: extractWasPriceFromHtml,
    extractFromHtml: extractFromHtml,
  };
});
