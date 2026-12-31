/**
 * Node-side driver for the listing-batch queue in extension/background.js, with `chrome`,
 * `fetch` and timers stubbed. Makes no network request. Prints what each scenario did as JSON.
 */
"use strict";

var fs = require("fs");
var path = require("path");
var vm = require("vm");

var source = fs.readFileSync(path.join(__dirname, "..", "..", "..", "extension", "background.js"), "utf-8");

function run(statuses, ids, cardCount) {
  return new Promise(function (resolve) {
    var sent = [];
    var badge = "";
    var title = "";
    var listener;
    var chrome = {
      storage: { sync: { get: function (defaults, done) { done(defaults); } } },
      action: {
        setBadgeText: function (o) { badge = o.text; },
        setBadgeBackgroundColor: function () {},
        setTitle: function (o) {
          title = o.title;
          if (title.indexOf("saved") !== -1) setImmediate(function () {
            resolve({ sent: sent, badge: badge, title: title });
          });
        },
      },
      runtime: { onMessage: { addListener: function (fn) { listener = fn; } } },
    };
    function fetch(url, options) {
      sent.push(JSON.parse(options.body).product_url);
      var status = statuses.length ? statuses.shift() : 202;
      if (status === 0) return Promise.reject(new Error("refused"));
      return Promise.resolve({
        ok: status < 300,
        status: status,
        json: function () { return Promise.resolve({}); },
      });
    }
    vm.runInNewContext(source, {
      chrome: chrome,
      fetch: fetch,
      setTimeout: function (fn) { setImmediate(fn); },
    });
    var payloads = ids.map(function (id) { return { product_url: id, current_price_cents: 1 }; });
    listener({ type: "FPT_CAPTURE_BATCH", payloads: payloads, cardCount: cardCount }, {}, function () {});
  });
}

(async function () {
  var result = {
    mixed: await run([429, 202, 400, 202], ["a", "b", "c"], 4),
    down: await run([0], ["a", "b", "c"], 3),
    clean: await run([], ["a"], 1),
    empty: await run([], [], 0),
  };
  process.stdout.write(JSON.stringify(result));
})();
