import { describe, expect, it } from 'vitest';
import { buildCards } from './cards';
import { formatPct, tidyCaps } from './format';
import { safeImageUrl } from './safe-url';
import type { Deal } from './types';

const deal = (over: Partial<Deal>): Deal => ({
  deal_id: 'd',
  lane: 'CLAIMED',
  rule: 'DEEP_DISCOUNT_CLAIMED',
  product_slug: 'braid',
  product_name: 'Braid',
  brand: 'Unknown',
  category: 'line',
  variant_pub_id: 'v1',
  variant_label: '10 lb',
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

describe('buildCards', () => {
  it('makes one card per product, priced from the cheapest variant', () => {
    const [card, ...rest] = buildCards([deal({}), deal({ variant_pub_id: 'v2', price_cents: 1500, discount_pct: 62.5 })]);
    expect(rest).toEqual([]);
    expect(card).toMatchObject({ priceCents: 1500, pct: 62, from: true, summary: '2 options', brand: null });
  });

  it('drops a non-https photo and a buy link on an unlisted host', () => {
    const [card] = buildCards([deal({ image_url: 'http://x.test/a.jpg', retailer_url: 'https://evil.test/a' })]);
    expect(card.image).toBeNull();
    expect(card.buyUrl).toBeNull();
    expect(safeImageUrl('javascript:alert(1)')).toBeNull();
    expect(safeImageUrl(null)).toBeNull();
  });

  it('keeps a photo on a listed host only', () => {
    const photo = 'https://cdn.shopify.com/s/files/1/0001/a.jpg?v=1';
    expect(buildCards([deal({ image_url: photo })])[0].image).toBe(photo);
    expect(safeImageUrl('https://rodlocker.com/cdn/shop/files/a.jpg')).not.toBeNull();
    for (const url of [
      'https://evil.example/a.jpg',
      'https://cdn.shopify.com.evil.example/a.jpg',
      'https://evil.myshopify.com/a.jpg',
      'https://cdn.shopify.com:8443/a.jpg',
      'https://cdn.shopify.com@evil.example/a.jpg',
      '//cdn.shopify.com/a.jpg',
    ]) {
      expect(safeImageUrl(url), url).toBeNull();
    }
  });
});

describe('labels', () => {
  it('never rounds a discount up', () => expect(formatPct(49.96)).toBe('49%'));
  it('title-cases shouted names but keeps model codes', () => {
    expect(tidyCaps('PERFORMANCE TEE XT-2000')).toBe('Performance Tee XT-2000');
    expect(tidyCaps('Revo SX')).toBe('Revo SX');
  });
});
