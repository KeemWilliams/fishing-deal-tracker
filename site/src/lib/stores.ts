import type { Card } from './cards';
import type { RetailerMeta } from './types';
import { formatDay } from './format';

export interface StoreRow {
  slug: string;
  name: string;
  /** The last listing was refused or failed, or is too old. */
  stale: boolean;
  /** Last good read; null if the store has never been read. */
  checkedAt: string | null;
  /** False for a store that has a product listed but is not in meta.json. */
  inFeed: boolean;
  /** Products on sale on each list. */
  top: number;
  mid: number;
}

/** What may be said about a store. "No deals" is only true of one we really read. */
export function storeStatus(row: StoreRow): { note: string; noDeals: boolean } {
  if (!row.inFeed) return { note: 'Check status unknown', noDeals: false };
  const day = row.checkedAt ? formatDay(row.checkedAt) : null;
  if (row.stale || !day) {
    return { note: `Couldn\u2019t check last time${day ? `. Last good check ${day}` : ''}`, noDeals: false };
  }
  return { note: `Checked ${day}`, noDeals: row.top + row.mid === 0 };
}

/**
 * Every store in meta.json, plus any with a product listed. Up-to-date stores
 * come first.
 */
export function storeRows(retailers: RetailerMeta[], top: Card[], mid: Card[]): StoreRow[] {
  const listed = new Map<string, string>();
  for (const card of [...top, ...mid]) if (!listed.has(card.stores[0])) listed.set(card.stores[0], card.storeName);
  const known = new Set(retailers.map((r) => r.slug));

  const rows = [
    ...retailers.map((r) => ({
      slug: r.slug,
      name: r.name,
      stale: r.stale,
      checkedAt: r.last_successful_fetch_at,
      inFeed: true,
    })),
    ...Array.from(listed)
      .filter(([slug]) => !known.has(slug))
      .map(([slug, name]) => ({ slug, name, stale: false, checkedAt: null, inFeed: false })),
  ];
  const count = (cards: Card[], slug: string) => cards.filter((c) => !c.soldOut && c.stores.includes(slug)).length;

  return rows
    .map((row) => ({ ...row, top: count(top, row.slug), mid: count(mid, row.slug) }))
    .sort((a, b) => Number(a.stale) - Number(b.stale) || b.top + b.mid - (a.top + a.mid) || a.name.localeCompare(b.name));
}
