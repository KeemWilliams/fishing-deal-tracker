// Renders the real pages from a small feed written to a temp folder.
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { experimental_AstroContainer as AstroContainer } from 'astro/container';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import ListPage from './ListPage.astro';
import ProductPage, { getStaticPaths } from '../pages/p/[slug].astro';
import NotFound from '../pages/404.astro';
import HowWeVerify from '../pages/how-we-verify.astro';
import { GET as listJson } from '../pages/list.json';
import { GET as historyJson, getStaticPaths as historyPaths } from '../pages/history/[slug].json';
import Privacy from '../pages/privacy.astro';
import type { Deal } from '../lib/types';

const generated_at = '2026-12-31T00:00:00Z';
const deal = (slug: string, variant: string, pct: number): Deal => ({
  deal_id: `${slug}-${variant}`,
  lane: 'CLAIMED',
  rule: 'DEEP_DISCOUNT_CLAIMED',
  product_slug: slug,
  product_name: `Item ${slug}`,
  brand: 'Unknown',
  category: 'reel',
  variant_pub_id: variant,
  variant_label: variant,
  retailer_slug: 'rodlocker',
  retailer_name: 'Rod Locker',
  retailer_url: `https://rodlocker.com/products/${slug}`,
  condition: 'NEW',
  seller_name: 'Rod Locker',
  seller_type: 'FIRST_PARTY',
  price_cents: 2000,
  shipping_cents: null,
  landed_price_cents: null,
  reference: null,
  claimed_reference: { kind: 'LIST', cents: 4000, inflated_vs_reference: false },
  discount_pct: pct,
  availability: 'IN_STOCK',
  stock_qty: null,
  first_confirmed_at: generated_at,
  last_confirmed_at: generated_at,
});
const offer = (availability: string) => ({
  retailer_slug: 'rodlocker',
  retailer_name: 'Rod Locker',
  url: 'https://rodlocker.com/products/x',
  condition: 'NEW',
  seller_name: 'Rod Locker',
  seller_type: 'FIRST_PARTY',
  price_cents: 4000,
  shipping_cents: null,
  availability,
  on_clearance: false,
  observed_at: generated_at,
});
const retailer = (slug: string, name: string, checked: string | null, stale = checked === null) => ({
  slug,
  name,
  health: 'HEALTHY',
  last_successful_fetch_at: checked,
  last_discovery_sweep_at: generated_at,
  stale,
});

const previousDir = process.env.FEED_LOCAL_DIR;
let dir = '';
let container: Awaited<ReturnType<typeof AstroContainer.create>>;

beforeAll(async () => {
  dir = await mkdtemp(join(tmpdir(), 'fpt-pages-'));
  const latest = join(dir, 'latest');
  await mkdir(join(latest, 'products'), { recursive: true });
  const put = (name: string, value: unknown) => writeFile(join(latest, name), JSON.stringify(value));
  await put('meta.json', {
    schema_version: 2,
    generated_at,
    retailers: [
      retailer('rodlocker', 'Rod Locker', generated_at),
      retailer('penn', 'Quiet Store', generated_at),
      retailer('thornebros', 'Stale With Deals', '2026-12-20T00:00:00Z', true),
      retailer('uglystik', 'Stale Empty', '2026-12-21T00:00:00Z', true),
      retailer('cabelas', 'Never Read', null),
    ],
  });
  const history = [deal('epsilon', 'e1', 52), deal('zeta', 'z1', 53)];
  const stale = { ...deal('delta', 'd1', 55), retailer_slug: 'thornebros', retailer_name: 'Stale With Deals' };
  await put('deals.json', { generated_at, deals: [deal('alpha', 'a1', 60), stale, ...history] });
  await put('deals-30-49.json', { generated_at, deals: [deal('beta', 'b1', 40), deal('gamma', 'g1', 35)] });
  const product = (slug: string, variants: unknown[]) => ({ slug, name: `Item ${slug}`, brand: 'Unknown', category: 'reel', variants });
  await put('products/alpha.json', product('alpha', [
    { variant_pub_id: 'a1', label: 'Deal size', attributes: {}, offers: [offer('IN_STOCK')], history: [] },
    { variant_pub_id: 'a2', label: 'Other size', attributes: {}, offers: [offer('OUT_OF_STOCK')], history: [] },
  ]));
  const checks = (prices: number[]) =>
    prices.map((price_cents, i) => ({ date: `2026-12-${29 + i}`, retailer_slug: 'rodlocker', condition_group: 'NEW', price_cents }));
  await put('products/epsilon.json', product('epsilon', [
    { variant_pub_id: 'e1', label: 'Same price', attributes: {}, offers: [offer('IN_STOCK')], history: checks([1449, 1449, 1449]) },
  ]));
  await put('products/zeta.json', product('zeta', [
    { variant_pub_id: 'z1', label: 'Moved price', attributes: {}, offers: [offer('IN_STOCK')], history: checks([2000, 1449]) },
  ]));
  await put('products/beta.json', product('beta', []));
  // gamma has no product file.
  process.env.FEED_LOCAL_DIR = dir;
  container = await AstroContainer.create();
});

afterAll(async () => {
  if (previousDir === undefined) delete process.env.FEED_LOCAL_DIR;
  else process.env.FEED_LOCAL_DIR = previousDir;
  await rm(dir, { recursive: true, force: true });
});

const list = (tier: 'top' | 'mid') => container.renderToString(ListPage, { props: { tier } });

describe('list pages', () => {
  it('hides the filters that would match nothing', async () => {
    const html = await list('top');
    expect(html).not.toContain('name="verified"');
    expect(html).not.toContain('name="sold"');
  });

  it('shows every store and counts only the read ones as up to date', async () => {
    const html = await list('top');
    for (const name of ['Rod Locker', 'Quiet Store', 'Stale With Deals', 'Stale Empty', 'Never Read']) {
      expect(html).toContain(name);
    }
    expect(html).toContain('2 of 5 stores up to date');
    expect(html).toContain('2 up to date, 3 not checked last time');
  });

  it('never says a stale store has no deals', async () => {
    const section = (await list('top')).split('id="stores"')[1].split('</section>')[0];
    const row = (name: string) => section.split('<li').find((li) => li.includes(name))!;
    expect(row('Quiet Store')).toContain('No deals today');
    for (const name of ['Stale With Deals', 'Stale Empty', 'Never Read']) {
      expect(row(name)).toContain('Couldn\u2019t check last time');
      expect(row(name)).not.toContain('No deals today');
    }
    expect(row('Stale With Deals')).toContain('Last good check Dec 19');
    expect(row('Stale With Deals')).toContain('?store=thornebros');
    expect(row('Never Read')).not.toContain('Last good check');
  });

  it('lists every deal without scripts, with working links and no dead controls', async () => {
    const html = await list('top');
    expect(html.match(/data-testid="deal-card"/g)).toHaveLength(4);
    expect(html).toContain('href="/p/alpha/"');
    expect(html).toContain('href="https://rodlocker.com/products/alpha"');
    // Save controls are there for scripts and hidden without them; the quick look is closed.
    const buttons = html.match(/<button[^>]*(data-save|id="saved-open")[^>]*>/g)!;
    expect(buttons).toHaveLength(5);
    for (const button of buttons) expect(button).toContain('needs-js');
    expect(html).toMatch(/<dialog id="look"(?![^>]*\sopen)/);
  });

  it('warns on a card whose store check is behind', async () => {
    expect(await list('top')).toContain('Store check behind. Last good check Dec 19');
  });

  it('shows the store section open, with counts linked to a filtered list', async () => {
    const html = await list('top');
    expect(html).toMatch(/<section[^>]*id="stores"/);
    expect(html).toContain('href="/?store=rodlocker"');
    expect(html).toContain('href="/under-50/?store=rodlocker"');
  });

  it('links a second-list card to its product page, or to the store when the file is missing', async () => {
    const html = await list('mid');
    expect(html).toContain('href="/p/beta/"');
    expect(html).not.toContain('href="/p/gamma/"');
    expect(html).toContain('href="https://rodlocker.com/products/gamma"');
  });
});

describe('list data', () => {
  it('has one record per product on both lists, with evidence from its history', async () => {
    const data = await (await listJson()).json();
    const byId = Object.fromEntries(data.items.map((i: { id: string }) => [i.id, i]));
    expect(Object.keys(byId).sort()).toEqual(['alpha', 'beta', 'delta', 'epsilon', 'gamma', 'zeta']);
    expect(byId.alpha).toMatchObject({ tier: 'top', page: 1, ev: ['x'] });
    expect(byId.gamma.tier).toBe('mid');
    expect(byId.gamma.page).toBeUndefined();
    expect(data.stores.find((s: { slug: string }) => s.slug === 'thornebros').stale).toBe(1);
  });
});

describe('history files', () => {
  it('has one per product page, with options, offers and history', async () => {
    const paths = await historyPaths();
    expect(paths.map((p) => p.params.slug).sort()).toEqual(['alpha', 'beta', 'epsilon', 'zeta']);
    const file = await historyJson({ props: paths.find((p) => p.params.slug === 'zeta')!.props }).json();
    expect(file.variants).toHaveLength(1);
    expect(file.variants[0]).toMatchObject({ id: 'z1', label: 'Moved price' });
    expect(file.variants[0].history).toEqual([
      ['2026-12-29', 'rodlocker', 'NEW', 2000],
      ['2026-12-30', 'rodlocker', 'NEW', 1449],
    ]);
    expect(file.variants[0].offers[0]).toMatchObject({ store: 'rodlocker', tier: 'top', pct: 53, pay: 2000 });
  });

  it('tells the list which option and condition the price belongs to', async () => {
    const data = await (await listJson()).json();
    const byId = Object.fromEntries(data.items.map((i: { id: string }) => [i.id, i]));
    expect(byId.zeta).toMatchObject({ v: 'z1', g: 'NEW' });
    expect(byId.gamma.v).toBeUndefined();
  });
});

describe('privacy page', () => {
  it('says what saving keeps, and where', async () => {
    const html = await container.renderToString(Privacy);
    expect(html).toContain('browser\'s storage on this device');
    expect(html).toContain('We do not receive that list');
    expect(html).toContain('Saved items live in this browser');
    expect(html).toContain('could technically read your');
  });
});

describe('product page', () => {
  const render = async (slug: string) => {
    const paths = await getStaticPaths();
    const path = paths.find((p) => p.params.slug === slug)!;
    return container.renderToString(ProductPage, { props: path.props, params: path.params });
  };

  it('is built for both lists, and only where a file exists', async () => {
    expect((await getStaticPaths()).map((p) => p.params.slug).sort()).toEqual(['alpha', 'beta', 'epsilon', 'zeta']);
  });

  it('shows the deal first, collapses the rest and gives a sold-out option no store button', async () => {
    const html = await render('alpha');
    expect(html).toContain('1 option on sale');
    expect(html).toContain('Other sizes and colours (1)');
    expect(html).not.toContain('at full price');
    expect(html.indexOf('Deal size')).toBeLessThan(html.indexOf('Other size'));
    expect(html).toContain('Sold out');
    expect(html.match(/data-testid="offer-outbound-link"/g)).toHaveLength(1);
  });

  it('does not promise price history it does not have', async () => {
    const html = await render('alpha');
    expect(html).not.toContain('class="spark"');
    expect(html).not.toMatch(/<meta name="description"[^>]*history/i);
  });

  it('says an unchanged price in words, dated from our first check', async () => {
    const html = await render('epsilon');
    expect(html).toContain('$14.49 every time we checked since Dec 29.');
    expect(html).not.toContain('class="spark"');
    expect(html).toContain('Price history, last 90 days');
  });

  it('charts a price that changed', async () => {
    const html = await render('zeta');
    expect(html).toContain('<svg');
    expect(html).not.toContain('every time we checked');
    // Real text with the chart, and nothing filled under the line.
    expect(html).toMatch(/High[^<]*\$20\.00/);
    expect(html).toMatch(/Low[^<]*\$14\.49/);
    expect(html).toMatch(/<span[^>]*>Dec 29<\/span>\s*<span[^>]*>Dec 30<\/span>/);
    expect(html).toContain('aria-label="Price history from $20.00 to $14.49 over the tracked period."');
    expect(html.match(/<path /g)).toHaveLength(1);
    expect(html).not.toContain('fill-opacity');
  });

  it('links back to the list the deal is on', async () => {
    expect(await render('beta')).toMatch(/href="\/under-50\/"[^>]*data-back/);
    expect(await render('alpha')).toMatch(/href="\/"[^>]*data-back/);
  });
});

describe('other pages', () => {
  it('has a 404 that says the deal may have ended', async () => {
    const html = await container.renderToString(NotFound);
    expect(html).toContain('may have ended');
    expect(html).toContain('See current deals');
  });

  it('says what today\u2019s discounts are measured against', async () => {
    const html = await container.renderToString(HowWeVerify);
    expect(html).toContain('Every discount shown today is measured against the store');
  });
});
