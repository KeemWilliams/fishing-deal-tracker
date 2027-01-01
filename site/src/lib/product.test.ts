import { describe, expect, it } from 'vitest';
import { buildCards } from './cards';
import { flatHistory, hasBest, hasChart, productOptions } from './product';
import type { Deal, Product, ProductOffer, ProductVariant } from './types';

const deal = (id: string, over: Partial<Deal> = {}): Deal => ({
  deal_id: id,
  lane: 'CLAIMED',
  rule: 'DEEP_DISCOUNT_CLAIMED',
  product_slug: 'braid',
  product_name: 'Braid',
  brand: 'Unknown',
  category: 'line',
  variant_pub_id: id,
  variant_label: id,
  retailer_slug: 'rodlocker',
  retailer_name: 'Rod Locker',
  retailer_url: 'https://rodlocker.com/products/braid',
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
  ...over,
});
const offer = (availability: ProductOffer['availability'] = 'IN_STOCK', price = 4000): ProductOffer => ({
  retailer_slug: 'rodlocker',
  retailer_name: 'Rod Locker',
  url: 'https://rodlocker.com/products/braid',
  condition: 'NEW',
  seller_name: 'Rod Locker',
  seller_type: 'FIRST_PARTY',
  price_cents: price,
  shipping_cents: null,
  availability,
  on_clearance: false,
  observed_at: '2026-12-02T00:00:00Z',
});
const variant = (id: string, offers = [offer()]): ProductVariant => ({
  variant_pub_id: id,
  label: id,
  attributes: {},
  offers,
  history: [],
});
const product = (variants: ProductVariant[]): Product => ({
  slug: 'braid',
  name: 'Braid',
  brand: 'Unknown',
  category: 'line',
  variants,
});

describe('productOptions', () => {
  it('puts deal variants first, best discount at the top, and the rest apart', () => {
    const top = [deal('a', { discount_pct: 55 }), deal('b', { discount_pct: 70, price_cents: 1200 })];
    const { groups, rest } = productOptions(product([variant('full'), variant('a'), variant('b')]), top, []);
    expect(groups.map((g) => g.tier)).toEqual(['top']);
    expect(groups[0].options.map((o) => o.id)).toEqual(['b', 'a']);
    expect(rest.map((o) => o.id)).toEqual(['full']);
  });

  it('counts the same options as the card does, in each list', () => {
    const top = [deal('a'), deal('b'), deal('b', { deal_id: 'b2', retailer_slug: 'powerpro' })];
    const mid = [deal('c', { discount_pct: 40 }), deal('d', { discount_pct: 35 })];
    const { groups } = productOptions(product([variant('a'), variant('b'), variant('c'), variant('d')]), top, mid);
    expect(groups.map((g) => [g.tier, g.count])).toEqual([
      ['top', 2],
      ['mid', 2],
    ]);
    expect(buildCards(top)[0].summary).toContain('2 options');
    expect(buildCards(mid)[0].summary).toContain('2 options');
  });

  it('lists a variant under each list that names it, so both cards agree', () => {
    const { groups } = productOptions(product([variant('a')]), [deal('a')], [deal('a', { discount_pct: 40 })]);
    expect(groups.map((g) => [g.tier, g.count])).toEqual([
      ['top', 1],
      ['mid', 1],
    ]);
  });

  it('keeps a deal whose variant the product file does not have', () => {
    const { groups } = productOptions(product([]), [deal('gone')], []);
    expect(groups[0].options[0]).toMatchObject({ id: 'gone', label: 'gone', soldOut: false });
    expect(groups[0].options[0].offers).toHaveLength(1);
  });

  it('marks a sold-out variant and does not count it while others are in stock', () => {
    const top = [deal('a'), deal('b', { availability: 'OUT_OF_STOCK', discount_pct: 80 })];
    const { groups, rest } = productOptions(
      product([variant('a'), variant('b', [offer('OUT_OF_STOCK')]), variant('c', [offer('OUT_OF_STOCK')])]),
      top,
      []
    );
    expect(groups[0].options.map((o) => [o.id, o.soldOut])).toEqual([
      ['a', false],
      ['b', true],
    ]);
    expect(groups[0].count).toBe(1);
    expect(rest[0].soldOut).toBe(true);
  });

  it('drops a full-price variant with nothing to show', () => {
    expect(productOptions(product([variant('x', [])]), [], []).rest).toEqual([]);
  });
});

describe('price history', () => {
  const point = (date: string, price_cents = 1449) => ({
    date,
    retailer_slug: 'rodlocker',
    condition_group: 'NEW' as const,
    price_cents,
  });
  it('charts only a price that changed between two different days', () => {
    expect(hasChart([])).toBe(false);
    expect(hasChart([point('2026-12-01'), point('2026-12-01', 900)])).toBe(false);
    expect(hasChart([point('2026-12-01'), point('2026-12-02')])).toBe(false);
    expect(hasChart([point('2026-12-01'), point('2026-12-02', 900)])).toBe(true);
  });
  it('gives an unchanged price and the first day we checked it', () => {
    expect(flatHistory([point('2026-12-30'), point('2026-12-29'), point('2026-12-31')])).toEqual({
      cents: 1449,
      since: '2026-12-29',
      mixed: false,
    });
    expect(flatHistory([point('2026-12-29')])).toBeNull();
    expect(flatHistory([point('2026-12-29'), point('2026-12-30', 900)])).toBeNull();
  });
});

describe('hasBest', () => {
  const group = (...deals: Deal[]) => productOptions(product([]), deals, []).groups[0].options;
  it('names a best deal only when one beats the rest', () => {
    expect(hasBest(group(deal('a', { discount_pct: 70 }), deal('b')))).toBe(true);
    expect(hasBest(group(deal('a', { price_cents: 900 }), deal('b')))).toBe(true);
    expect(hasBest(group(deal('a'), deal('b')))).toBe(false);
    expect(hasBest(group(deal('a')))).toBe(false);
  });
  it('orders equal deals by size, numbers read as numbers', () => {
    expect(group(deal('10 lb'), deal('6 lb'), deal('8 lb')).map((o) => o.label)).toEqual(['6 lb', '8 lb', '10 lb']);
  });
});
