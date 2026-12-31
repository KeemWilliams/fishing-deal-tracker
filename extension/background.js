/**
 * MV3 service worker: the ONLY place this extension makes a network
 * request. Content scripts run in the retailer page's origin and are
 * subject to that page's CSP/CORS -- routing the POST through the
 * background worker instead means:
 *   - the ingest endpoint/token never has to be reachable-and-CORS-
 *     enabled from arbitrary retailer origins (no `Access-Control-*`
 *     configuration needed on the server, see fpt/capture/server.py);
 *   - a hostile page's own script cannot observe or tamper with the
 *     request (different execution context, no shared JS heap);
 *   - the bearer token (if configured) is read from chrome.storage.sync
 *     here and never touches the page context at all.
 */
"use strict";

var DEFAULT_ENDPOINT = "http://localhost:8787/v1/captures";

function getOptions() {
  return new Promise(function (resolve) {
    chrome.storage.sync.get({ endpoint: DEFAULT_ENDPOINT, token: "" }, function (items) {
      resolve(items);
    });
  });
}

function postCapture(payload, options) {
  var headers = { "Content-Type": "application/json" };
  if (options.token) {
    headers["Authorization"] = "Bearer " + options.token;
  }
  return fetch(options.endpoint, {
    method: "POST",
    headers: headers,
    body: JSON.stringify(payload),
  })
    .then(function (response) {
      return response
        .json()
        .catch(function () {
          return {};
        })
        .then(function (body) {
          return { ok: response.ok, status: response.status, body: body };
        });
    })
    .catch(function (err) {
      return { ok: false, status: 0, body: { error: { message: String(err) } } };
    });
}

function setBadge(ok) {
  try {
    chrome.action.setBadgeText({ text: ok ? "✓" : "!" });
    chrome.action.setBadgeBackgroundColor({ color: ok ? "#2e7d32" : "#c62828" });
    setTimeout(function () {
      chrome.action.setBadgeText({ text: "" });
    }, 4000);
  } catch (err) {
    // action API may be unavailable in some contexts (e.g. during extension update) --
    // the badge is a convenience indicator only, never load-bearing.
  }
}

// -----------------------------------------------------------------------------------------------
// Listing batches. The ingest server takes one capture per request, at most 30 a minute
// (fpt/capture/server.py), so a page of cards is queued and sent one at a time.
// -----------------------------------------------------------------------------------------------

var SEND_GAP_MS = 2100;
var RATE_LIMIT_WAIT_MS = 10000;
var MAX_RATE_LIMIT_RETRIES = 12;

var queue = [];
var draining = false;
var tally = { saved: 0, failed: 0, skipped: 0 };

function wait(ms) {
  return new Promise(function (resolve) {
    setTimeout(resolve, ms);
  });
}

function itemKey(payload) {
  return [payload.product_url, payload.variant_label_raw || "", payload.current_price_cents].join("|");
}

// The badge says it in text, not colour alone, and the tooltip says it in words. Calling an
// extension API per item also keeps the service worker alive through a long batch.
function showStatus(text, color, title) {
  try {
    chrome.action.setBadgeText({ text: text });
    chrome.action.setBadgeBackgroundColor({ color: color });
    chrome.action.setTitle({ title: "Fishing Deal Capture: " + title });
  } catch (err) {
    // indicator only
  }
}

function summary() {
  return tally.saved + " saved, " + tally.failed + " failed, " + tally.skipped +
    " cards skipped (no readable price and was-price)";
}

function enqueue(payloads, cardCount) {
  tally.skipped += Math.max(0, cardCount - payloads.length);
  var queued = Object.create(null);
  queue.forEach(function (payload) {
    queued[itemKey(payload)] = true;
  });
  payloads.forEach(function (payload) {
    if (!queued[itemKey(payload)]) queue.push(payload);
  });
  if (!draining) drain();
}

async function drain() {
  draining = true;
  var options = await getOptions();
  var retries = 0;
  var stopped = null;

  while (queue.length > 0) {
    showStatus(String(queue.length), "#1565c0", "sending, " + queue.length + " left");
    var result = await postCapture(queue[0], options);
    if (result.status === 429 && retries < MAX_RATE_LIMIT_RETRIES) {
      retries += 1;
      await wait(RATE_LIMIT_WAIT_MS);
      continue;
    }
    retries = 0;
    if (result.ok) {
      tally.saved += 1;
    } else if (result.status === 400 || result.status === 413) {
      tally.failed += 1; // this item is bad; the rest may be fine
    } else {
      // Server down, wrong token or database off: every item would fail the same way.
      stopped = "stopped (" + (result.status ? "HTTP " + result.status : "server not reachable") +
        "), " + queue.length + " not sent. Fix it and reload the page";
      tally.failed += queue.length;
      queue = [];
      break;
    }
    queue.shift();
    if (queue.length > 0) await wait(SEND_GAP_MS);
  }

  var ok = !stopped && tally.failed === 0 && tally.saved > 0;
  var nothing = !stopped && tally.failed === 0 && tally.saved === 0;
  showStatus(
    ok ? "✓" : nothing ? "0" : "!",
    ok ? "#2e7d32" : "#c62828",
    (stopped ? stopped + ". " : "") + summary()
  );
  tally = { saved: 0, failed: 0, skipped: 0 };
  draining = false;
}

chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  if (message && message.type === "FPT_CAPTURE_BATCH" && Array.isArray(message.payloads)) {
    enqueue(message.payloads, Number(message.cardCount) || 0);
    return false; // answered by the badge, not by a reply
  }
  if (!message || message.type !== "FPT_CAPTURE") return false;

  getOptions()
    .then(function (options) {
      return postCapture(message.payload, options);
    })
    .then(function (result) {
      setBadge(result.ok);
      sendResponse(result);
    });

  return true; // keep the message channel open for the async sendResponse above
});
