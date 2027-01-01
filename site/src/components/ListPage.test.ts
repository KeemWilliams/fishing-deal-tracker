import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { experimental_AstroContainer as AstroContainer } from 'astro/container';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import ListPage from './ListPage.astro';
import type { Category, Deal } from '../lib/types';

// A Record, so a new Category does not type-check until it is listed here.
const EVERY_CATEGORY = Object.keys({
  rod: 1, reel: 1, combo: 1, soft_bait: 1, hard_bait: 1, line: 1, terminal: 1, net: 1,
  electronics: 1, kayak: 1, apparel: 1, tackle_storage: 1, tools: 1, waders: 1, other: 1,
} satisfies Record<Category, 1>);

// A category the feed could gain before the site knows about it.
const UNLISTED = 'fly_gear';

const deal = (category: string): Deal => ({
  deal_id: category,
  lane: 'CLAIMED',
  rule: 'DEEP_DISCOUNT_CLAIMED',
  product_slug: `item-${category}`,
  product_name: `Item ${category}`,
  brand: 'Unknown',
  category: category as Category,
  variant_pub_id: category,
  variant_label: 'Default Title',
  retailer_slug: 'rodlocker',
  retailer_name: 'Rod Locker',
  retailer_url: 'https://rodlocker.com/products/item',
  condition: 'NEW',
  seller_name: 'Rod Locker',
  seller_type: 'FIRST_PARTY',
  price_cents: 2000,
  shipping_cents: null,
  landed_price_cents: null,
  reference: null,
  claimed_reference: { kind: 'LIST', cents: 4000, inflated_vs_reference: false },
  discount_pct: 50,
  availability: 'IN_STOCK',
  stock_qty: null,
  first_confirmed_at: '2026-12-01T00:00:00Z',
  last_confirmed_at: '2026-12-02T00:00:00Z',
});

describe('ListPage category buttons', () => {
  const previousDir = process.env.FEED_LOCAL_DIR;
  let dir = '';
  let buttons: string[] = [];

  beforeAll(async () => {
    dir = await mkdtemp(join(tmpdir(), 'fpt-feed-'));
    await mkdir(join(dir, 'latest'));
    const generated_at = '2026-12-02T00:00:00Z';
    // Reversed, so the order on the page cannot come from the order in the feed.
    const deals = [...EVERY_CATEGORY, UNLISTED].reverse().map(deal);
    await writeFile(join(dir, 'latest', 'meta.json'), JSON.stringify({ schema_version: 2, generated_at, retailers: [] }));
    await writeFile(join(dir, 'latest', 'deals.json'), JSON.stringify({ generated_at, deals }));
    process.env.FEED_LOCAL_DIR = dir;

    const container = await AstroContainer.create();
    const html = await container.renderToString(ListPage, { props: { tier: 'top' } });
    buttons = Array.from(html.matchAll(/<button[^>]*\sdata-cat="([^"]+)"/g), (m) => m[1]);
  });

  afterAll(async () => {
    if (previousDir === undefined) delete process.env.FEED_LOCAL_DIR;
    else process.env.FEED_LOCAL_DIR = previousDir;
    await rm(dir, { recursive: true, force: true });
  });

  it.each(EVERY_CATEGORY)('has a button for %s deals', (category) => {
    expect(buttons).toContain(category);
  });

  it('still has a button for a category the site does not list yet', () => {
    expect(buttons).toContain(UNLISTED);
  });

  it('starts with All and ends with Other gear', () => {
    expect(buttons[0]).toBe('all');
    expect(buttons.at(-1)).toBe('other');
  });
});
