import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import type { DealsFeed, FeedMeta, Product } from './types';

// Build-time feed loader. Astro pages are statically generated, so this runs
// during `astro build` / `astro dev`, never in the browser -- see
// public/scripts/feed-status.js for the client-side re-check that runs after
// the page has loaded (that one *does* use PUBLIC_FEED_BASE_URL, over HTTP,
// because it runs in the visitor's browser after the feed is already
// published -- there's no chicken-and-egg problem there).
//
// This module used to `fetch()` PUBLIC_FEED_BASE_URL at build time too, but
// on GitHub Pages the export and the site build happen in the same CI run
// (see .github/workflows/pages.yml): the feed the build would fetch isn't
// published anywhere yet when the build starts. Reading the exported
// `latest/` tree straight off the runner's filesystem (FEED_LOCAL_DIR, set
// by `fpt export --storage local` a step earlier in that workflow) avoids
// the chicken-and-egg problem entirely.
//
// Contract: apps/fishing-price-tracker/contracts/export.schema.json
// (architecture doc section 3.4). This site only reads the export; it never
// talks to the tracker's database.

// Resolved from the project root (process.cwd(), which `astro build`/`astro
// dev` always run from), not from import.meta.url -- the build bundles this
// module into dist/.prerender/chunks/, so a path relative to the *source*
// file's location no longer points at sample-data/ once bundled.
const SAMPLE_DIR = resolve(process.cwd(), 'sample-data');

const SUPPORTED_SCHEMA_VERSION = 2;

// Cloudflare Pages sets CF_PAGES during its build; astro build sets
// NODE_ENV=production unless a caller has already set it explicitly (e.g.
// `NODE_ENV=development astro build` for a local prod-mode smoke test keeps
// the sample-data fallback). Either signal means "this is a real deploy, not
// local dev" -- falling back to the bundled sample feed there would silently
// ship fake deals instead of failing loudly on a misconfigured environment.
function isProductionBuild(): boolean {
  return Boolean(process.env.CF_PAGES) || process.env.NODE_ENV === 'production';
}

/**
 * Directory holding an exported feed's `latest/` tree (meta.json,
 * deals.json, products/<slug>.json) -- the same base directory
 * `EXPORT_LOCAL_DIR` pointed `python run.py export` at (see
 * fpt/export/storage.py's LocalStorage, which always writes under
 * `<base>/latest/...`). Returns `undefined` only when it's safe to fall
 * back to the bundled sample feed (local, non-production dev).
 */
export function feedLocalDir(): string | undefined {
  const dir = process.env.FEED_LOCAL_DIR;
  if (!dir) {
    if (isProductionBuild()) {
      throw new Error(
        'FEED_LOCAL_DIR is not set. Refusing to fall back to bundled sample data in a ' +
          'production build (CF_PAGES or NODE_ENV=production) -- set FEED_LOCAL_DIR to the ' +
          'directory an `fpt export` (EXPORT_STORAGE_BACKEND=local) run wrote to. Sample data ' +
          'is for local development only (NODE_ENV=development).'
      );
    }
    return undefined;
  }
  return dir;
}

async function readLocalJson<T>(dir: string, relPath: string): Promise<T> {
  const raw = await readFile(resolve(dir, 'latest', relPath), 'utf-8');
  return JSON.parse(raw) as T;
}

async function readSampleJson<T>(relativePath: string): Promise<T> {
  const raw = await readFile(resolve(SAMPLE_DIR, relativePath), 'utf-8');
  return JSON.parse(raw) as T;
}

function assertSchemaVersion(version: number, source: string): void {
  if (version !== SUPPORTED_SCHEMA_VERSION) {
    throw new Error(
      `${source} reports schema_version ${version}, but this site build expects ${SUPPORTED_SCHEMA_VERSION}. ` +
        `Update src/lib/feed.ts (and the page templates) before shipping against the new schema.`
    );
  }
}

export async function loadMeta(): Promise<FeedMeta> {
  const dir = feedLocalDir();
  if (!dir) {
    const meta = await readSampleJson<FeedMeta>('latest/meta.json');
    return { ...meta, is_sample_data: true };
  }
  const meta = await readLocalJson<FeedMeta>(dir, 'meta.json');
  assertSchemaVersion(meta.schema_version, `${dir}/latest/meta.json`);
  return meta;
}

export async function loadDeals(): Promise<DealsFeed> {
  const dir = feedLocalDir();
  if (!dir) {
    return readSampleJson<DealsFeed>('latest/deals.json');
  }
  return readLocalJson<DealsFeed>(dir, 'deals.json');
}

/**
 * The 30 to 49.99% file. `null` means this export did not write it, which the
 * page reports differently from an empty list. Bad JSON still fails the build.
 */
export async function loadSecondTierDeals(): Promise<DealsFeed | null> {
  const dir = feedLocalDir();
  try {
    return dir
      ? await readLocalJson<DealsFeed>(dir, 'deals-30-49.json')
      : await readSampleJson<DealsFeed>('latest/deals-30-49.json');
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === 'ENOENT') return null;
    throw err;
  }
}

/**
 * Every product that gets a /p/<slug>/ page. The list pages use the same set,
 * so a card never links to a page that was not built.
 */
export async function loadProductPages(): Promise<Product[]> {
  // Sample mode: every bundled product. A real feed has no product index, so
  // take the products named by a deal in either list.
  if (!feedLocalDir()) return loadAllSampleProducts();
  const { deals } = await loadDeals();
  const second = (await loadSecondTierDeals())?.deals ?? [];
  const slugs = Array.from(new Set([...deals, ...second].map((d) => d.product_slug))).filter((slug) => SLUG.test(slug));
  const products = await Promise.all(slugs.map((slug) => loadProduct(slug)));
  return products.filter((product): product is Product => product !== null);
}

// A slug becomes a file path and a URL, so only plain names are followed.
const SLUG = /^[a-z0-9][a-z0-9._-]*$/i;

/** The slug inside a file names its page and history file, so it must be the one asked for. */
function checkSlug(product: Product, slug: string): Product {
  if (product.slug !== slug) {
    throw new Error(
      `Product file products/${slug}.json has slug ${JSON.stringify(product.slug)}. The two must match; fix the export.`
    );
  }
  return product;
}

export async function loadProduct(slug: string): Promise<Product | null> {
  if (!SLUG.test(slug)) return null;
  const dir = feedLocalDir();
  let product: Product;
  try {
    product = dir
      ? await readLocalJson<Product>(dir, `products/${slug}.json`)
      : await readSampleJson<Product>(`products/${slug}.json`);
  } catch {
    return null;
  }
  return checkSlug(product, slug);
}

export async function loadAllSampleProducts(): Promise<Product[]> {
  // Only used by getStaticPaths in dev/sample mode. In production the
  // product slug list comes from deals.json itself (loadDeals), so we never
  // need a "list all products" endpoint from the feed.
  const meta = await readSampleJson<{ slugs: string[] }>('products/index.json');
  const products = await Promise.all(
    meta.slugs.map(async (slug) => {
      if (!SLUG.test(slug)) throw new Error(`Sample index has an unusable slug: ${JSON.stringify(slug)}`);
      return checkSlug(await readSampleJson<Product>(`products/${slug}.json`), slug);
    })
  );
  return products;
}

/** A feed export older than this is treated as stale in the UI. */
export const STALE_FEED_THRESHOLD_MS = 36 * 60 * 60 * 1000; // the crawl is daily

export function isFeedStale(generatedAt: string, now: Date = new Date()): boolean {
  const generated = new Date(generatedAt).getTime();
  if (Number.isNaN(generated)) return true;
  return now.getTime() - generated > STALE_FEED_THRESHOLD_MS;
}
