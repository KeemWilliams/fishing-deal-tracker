import { describe, expect, it } from 'vitest';
import { storeRows, storeStatus } from './stores';
import { comparisonLine } from './format';
import type { Card } from './cards';
import type { Deal, RetailerMeta } from './types';

const retailer = (slug: string, over: Partial<RetailerMeta> = {}): RetailerMeta => ({
  slug,
  name: slug.toUpperCase(),
  health: 'HEALTHY',
  last_successful_fetch_at: '2026-12-31T00:00:00Z',
  last_discovery_sweep_at: '2026-12-31T00:00:00Z',
  stale: false,
  ...over,
});
const card = (stores: string[], soldOut = false) => ({ stores, storeName: stores[0], soldOut }) as Card;

describe('storeRows', () => {
  const rows = storeRows(
    [
      retailer('never', { stale: true, last_successful_fetch_at: null }),
      retailer('stale_deals', { stale: true, last_successful_fetch_at: '2026-12-20T00:00:00Z' }),
      retailer('stale_empty', { stale: true }),
      retailer('quiet'),
      retailer('busy'),
    ],
    [card(['busy']), card(['busy', 'stale_deals']), card(['busy'], true)],
    [card(['stale_deals'])]
  );
  const by = (slug: string) => rows.find((r) => r.slug === slug)!;

  it('shows every store in the feed, up-to-date ones first', () => {
    expect(rows.map((r) => r.slug)).toEqual(['busy', 'quiet', 'stale_deals', 'never', 'stale_empty']);
  });
  it('says no deals only for a store that was really read', () => {
    expect(rows.filter((r) => storeStatus(r).noDeals).map((r) => r.slug)).toEqual(['quiet']);
  });
  it('says a stale store could not be checked, with the last good date if there is one', () => {
    expect(storeStatus(by('stale_deals')).note).toBe('Couldn\u2019t check last time. Last good check Dec 19');
    expect(storeStatus(by('never')).note).toBe('Couldn\u2019t check last time');
    expect(storeStatus(by('busy')).note).toBe('Checked Dec 30');
  });
  it('keeps the counts of a stale store that still has deals', () => {
    expect([by('stale_deals').top, by('stale_deals').mid]).toEqual([1, 1]);
  });
  it('claims nothing about a store with deals that the feed does not list', () => {
    const [row] = storeRows([], [card(['new_store'])], []);
    expect(row.inFeed).toBe(false);
    expect(storeStatus(row)).toEqual({ note: 'Check status unknown', noDeals: false });
  });
});

describe('comparisonLine', () => {
  const claimed = (kind: 'LIST' | 'WAS') => ({ lane: 'CLAIMED', claimed_reference: { kind } }) as Deal;
  const verified = { lane: 'VERIFIED', claimed_reference: null } as Deal;

  it('follows the data', () => {
    expect(comparisonLine([claimed('LIST')])).toBe(
      "Every discount shown today is measured against the store's own list price. We have not confirmed that an item ever sold at that price."
    );
    expect(comparisonLine([claimed('LIST'), claimed('WAS')])).toContain('own list or "was" price');
    expect(comparisonLine([claimed('LIST'), verified, verified])).toBe(
      "1 of 3 discounts shown today is measured against the store's own list price. The rest are measured against prices we recorded."
    );
    expect(comparisonLine([verified])).toBe('Every discount shown today is measured against prices we recorded.');
    expect(comparisonLine([])).toBeNull();
  });
});
