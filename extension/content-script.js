/**
 * Content script: runs in the context of a product page, or a clearance
 * listing page the owner opened, on a configured retailer (see manifest.json's `matches` and lib/site-configs.js).
 *
 * Privacy/scope note (see README.md "Privacy" section): this script only
 * reads product/price data already visible on the page (JSON-LD the
 * retailer itself published for SEO, plus one small DOM read for a
 * variant label). It never reads cookies, localStorage, form fields, or
 * any personal/account data, and it never runs on any page outside the
 * `matches` patterns below. Nothing is sent anywhere from this file --
 * it hands the extracted candidate to the background service worker via
 * `chrome.runtime.sendMessage`, and the background script is the only
 * place a network request is made (see background.js's docstring for
 * why: avoids page-context CORS/credential exposure entirely).
 *
 * Read-only, always: it never clicks, scrolls, loads more, paginates,
 * navigates, writes to the DOM or fetches. It reads once, what the owner's
 * own page view has already rendered. Do not change that.
 */
(function () {
  "use strict";

  function readVariantLabel(siteConfig) {
    if (!siteConfig || !siteConfig.variantSelector) return null;
    try {
      var el = document.querySelector(siteConfig.variantSelector);
      if (!el) return null;
      var text = (el.textContent || "").trim();
      return text || null;
    } catch (err) {
      // A selector that no longer matches the page's current markup must never break capture
      // of the rest of the fields -- this is best-effort enrichment, not a required field.
      return null;
    }
  }

  function buildCapturePayload() {
    var siteConfig = FPTSiteConfigs.getSiteConfig(location.hostname);
    var html = document.documentElement.outerHTML;

    var extracted = FPTExtractor.extractFromHtml(html, {
      pageUrl: location.href,
      siteConfig: siteConfig,
    });
    if (!extracted) return null;

    if (!extracted.variant_label_raw) {
      extracted.variant_label_raw = readVariantLabel(siteConfig);
    }
    if (siteConfig && siteConfig.retailerHint && !extracted.retailer_hint) {
      extracted.retailer_hint = siteConfig.retailerHint;
    }
    extracted.captured_at = new Date().toISOString();
    return extracted;
  }

  function sendMessage(message) {
    try {
      chrome.runtime.sendMessage(message);
    } catch (err) {
      // Extension context can be invalidated mid-navigation (e.g. the user closed the tab or
      // the extension was reloaded); never throw out of a content script for this.
    }
  }

  function isRendered(el) {
    if (typeof el.checkVisibility === "function") {
      return el.checkVisibility({ checkVisibilityCSS: true });
    }
    return el.getClientRects().length > 0;
  }

  function runListing(siteConfig) {
    var listing = siteConfig.listing;
    // Hand the extractor only the JSON-LD and the cards the owner can actually see, so nothing
    // else on the page (header, account name) is even read.
    var cards = Array.prototype.filter.call(document.querySelectorAll(listing.card), isRendered);
    var scripts = Array.prototype.slice.call(document.querySelectorAll('script[type="application/ld+json"]'));
    var html = scripts.concat(cards).map(function (el) {
      return el.outerHTML;
    }).join("\n");

    var items = FPTExtractor.extractListingFromHtml(html, {
      pageUrl: location.href,
      siteConfig: siteConfig,
    });
    var capturedAt = new Date().toISOString();
    items.forEach(function (item) {
      item.retailer_hint = siteConfig.retailerHint;
      item.captured_at = capturedAt;
    });
    // Sent even when empty: the badge then tells the owner that nothing could be read.
    sendMessage({ type: "FPT_CAPTURE_BATCH", payloads: items, cardCount: cards.length });
  }

  function run() {
    var siteConfig = FPTSiteConfigs.getSiteConfig(location.hostname);
    if (siteConfig && siteConfig.listing) {
      if (siteConfig.listing.pathRegex.test(location.pathname)) {
        runListing(siteConfig);
        return;
      }
      // Off the clearance pages, only stores that also capture single product pages go on.
      if (!siteConfig.productPathRegex || !siteConfig.productPathRegex.test(location.pathname)) return;
    }
    var payload = buildCapturePayload();
    if (payload) {
      sendMessage({ type: "FPT_CAPTURE", payload: payload });
    }
  }

  // Product pages on these platforms render JSON-LD server-side, so it's present by the time
  // `document_idle` content scripts run (see manifest.json's run_at) -- no MutationObserver or
  // polling needed for the MVP.
  run();
})();
