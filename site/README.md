# Fishing Price Tracker — Site

Public MVP frontend for the deep-discount fishing gear tracker. Astro static site, deployed to
Cloudflare Pages. Reads the deals feed the scraper/db side publishes; never talks to the tracker's
database directly.

Design reference: `knowledge/architecture/fishing-price-tracker-mvp-architecture.md` (section 3.4
"Export contract" and section 6 "Deal Detection").

## Stack

- Astro (static output)
- Tailwind CSS v4
- No client-side framework. `src/scripts/list-logic.ts` holds the list's filtering, sorting, URL
  state, wording and card markup as pure functions: the build renders the first list with it, the
  browser (`src/scripts/list.ts`) re-renders with it from `/list.json`, and vitest runs it directly.
  `src/lib/list-data.ts` builds that file (one record per product). `public/scripts/` holds
  `list-head.js`, `back.js`, `images.js` (broken photos) and `feed-status.js` (stale feed).

Quick look, saved items and share links (`src/scripts/quick-look.ts`, `look-logic.ts`, `saved.ts`):

- `history/<slug>.json` is written at build time for each product page (`src/lib/history-data.ts`) and fetched when
  the quick look opens.
- The panel's chart uses only the store, option and condition behind the card's price. The product page chart still
  shows the lowest price per day across stores, and says so.
- Saved items are kept in `localStorage` under `tackle-deals:saved`. Nothing is sent anywhere.
- `#p=<item id>` opens that deal on a list page. `?saved=1` is the saved view.

## Running locally

```bash
npm install
npm run dev      # http://localhost:4321
npm run build    # astro check && astro build -> dist/, then fails if a page has no CSP
npm run preview
```

No environment variables are required for local dev. With `PUBLIC_FEED_BASE_URL` unset, the site
reads the bundled sample feed in `sample-data/` instead of a live feed (see below).

## Feed contract

Set `PUBLIC_FEED_BASE_URL` (see `.env.example`) to the base URL the export job publishes to, e.g.
`https://data.tackledeals.example/latest`. The site expects, under that base URL:

- `meta.json` — export metadata, retailer health, counts, thresholds
- `deals.json`: the 50%+ deals, listed on `/`
- `deals-30-49.json`: the 30 to 49.99% deals, listed on `/under-50/`. If an export omits it, that
  page says the list is not available
- `products/<slug>.json` — per-product variant/offer/history detail, used by `/p/<slug>/`

The CSP allows `connect-src 'self'` only, so that base URL must be on the site's own origin (the
Pages workflow uses `/fishing-deal-tracker/feed`). Photos load only from the enabled stores' `allowed_hosts` in `../config/retailers.yaml` and
`cdn.shopify.com` (`IMAGE_HOSTS` in `src/lib/safe-url.ts`, read at build time). The sample feed's `picsum.photos` images are
not listed, so local dev shows the text plates.

`src/lib/types.ts` mirrors `export.schema.json` and `src/lib/feed.ts` checks `schema_version` at
build time — a schema bump on the scraper side should fail this site's build loudly rather than
render silently-wrong data. Update both files together when the schema changes.

If `PUBLIC_FEED_BASE_URL` is set but unreachable, `npm run build` fails on purpose. A misconfigured
production feed URL should not silently ship stale sample data.

### Sample data (local dev only)

`sample-data/` contains a small, clearly-fictional feed (`latest/meta.json`, `latest/deals.json`,
`products/*.json`) covering all three deal lanes (verified / retailer-claimed / used) and several
categories, so the UI can be built and reviewed without a live backend. `FeedMeta.is_sample_data` is
set only when this fallback is used, and the home page renders an amber "sample data" banner
whenever it's true. **This flag and banner must never appear in a production build** — that only
happens if `PUBLIC_FEED_BASE_URL` is left unset in the deploy environment, which would be a
deployment misconfiguration, not a site bug.

## Decisions made here (not fully specified in the architecture doc)

- **Repo path**: the architecture doc's repo layout (section 10.2) shows a separate
  `apps/fishing-price-tracker-site/` app. The actual repo consolidated into
  `apps/fishing-price-tracker/` with `db/`, `scraper/`, and this `site/` as subfolders. This app
  follows that convention; adjust deploy config accordingly if the two are ever reconciled.
- **Layout**: follows `knowledge/design/fishing-tracker-apple-style-redesign.md`. One card per
  product (`src/lib/cards.ts`), two discount sections, light and dark from the system setting.
- **`schema_version`**: pinned to `2` (the version shown in the doc's example payloads). Bump
  `SUPPORTED_SCHEMA_VERSION` in `src/lib/feed.ts` when the export format changes.
- **Stale-feed threshold**: 36 hours, because the crawl is daily. Set in `src/lib/feed.ts` and
  `public/scripts/feed-status.js`.
- **Price alerts / email signup**: none yet. `/watch/*` and `/unsubscribed/` are inert placeholder
  pages.
- **Product name**: undecided. `SITE_NAME` in `src/lib/site-config.ts` is the single place the
  working name "Tackle Deals" lives; rename there when a real name is chosen.
- **Outbound retailer links**: plain `<a>` tags, `target="_blank" rel="noopener noreferrer"`, no
  query-string additions of any kind (no affiliate tags, no UTM params), per the coding task.

## Accessibility notes

- All interactive controls (filters, outbound links, the disabled watch-signup button) are native
  `<button>`/`<a>`/`<select>`/`<input>` elements — keyboard reachable by default.
- The filter form's result count is an `aria-live="polite"` region so screen reader users get
  feedback when a filter change changes what's shown.
- Outbound links carry a visually-hidden "(opens in a new tab)" suffix.
- Condition badges use both color and text (never color alone) to distinguish new vs. used.

## Known gaps / follow-ups for QA

- Product page history table is a plain HTML table (not a chart). Fine for MVP; a chart is an
  enhancement.
- Each list page renders every card into its HTML (so it works without scripts); with scripts it
  shows 48 at a time from `/list.json`. With thousands of products, cap the HTML.
- The client-side stale-feed poll (`public/scripts/feed-status.js`) only runs when
  `PUBLIC_FEED_BASE_URL` is set (i.e., never in local/sample mode) — this is intentional, not a bug.
