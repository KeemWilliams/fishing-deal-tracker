import type { Condition, Deal } from './types';

export function formatCents(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return 'Price unknown';
  return (cents / 100).toLocaleString('en-US', {
    style: 'currency',
    currency: 'USD',
  });
}

export function formatPct(pct: number): string {
  // Always the floor: 49.6 must read 49%, never round up into the next tier.
  return `${Math.floor(pct)}%`;
}

const RELATIVE_UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['year', 60 * 60 * 24 * 365],
  ['month', 60 * 60 * 24 * 30],
  ['week', 60 * 60 * 24 * 7],
  ['day', 60 * 60 * 24],
  ['hour', 60 * 60],
  ['minute', 60],
];

const relativeFormatter = new Intl.RelativeTimeFormat('en-US', { numeric: 'auto' });

/** "3 hours ago" style label for last-checked timestamps. */
export function formatRelativeTime(isoString: string, now: Date = new Date()): string {
  const then = new Date(isoString);
  if (Number.isNaN(then.getTime())) return 'unknown';

  const diffSeconds = Math.round((then.getTime() - now.getTime()) / 1000);
  const absSeconds = Math.abs(diffSeconds);

  if (absSeconds < 60) return 'just now';

  for (const [unit, secondsInUnit] of RELATIVE_UNITS) {
    if (absSeconds >= secondsInUnit) {
      const value = Math.round(diffSeconds / secondsInUnit);
      return relativeFormatter.format(value, unit);
    }
  }
  return 'just now';
}

export function formatAbsoluteTime(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return 'unknown time';
  // No `timeZoneName` option here: it renders inconsistently (or throws)
  // across ICU builds. "UTC" is stated explicitly instead since these
  // timestamps come straight from the feed in UTC.
  return `${date.toLocaleString('en-US', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'UTC',
  })} UTC`;
}

const CONDITION_LABELS: Record<Condition, string> = {
  NEW: 'New',
  NEW_OPEN_BOX: 'Open box',
  REFURBISHED: 'Refurbished',
  USED_LIKE_NEW: 'Used, like new',
  USED_VERY_GOOD: 'Used, very good',
  USED_GOOD: 'Used, good',
  USED_ACCEPTABLE: 'Used, acceptable',
  USED_UNGRADED: 'Used, condition not graded',
};

export function conditionLabel(condition: Condition): string {
  return CONDITION_LABELS[condition] ?? condition;
}

export function isUsedCondition(condition: Condition): boolean {
  return condition !== 'NEW';
}

const CATEGORY_LABELS: Record<string, string> = {
  rod: 'Rods',
  reel: 'Reels',
  combo: 'Combos',
  soft_bait: 'Soft baits',
  hard_bait: 'Hard baits',
  line: 'Line',
  terminal: 'Terminal tackle',
  net: 'Nets',
  electronics: 'Electronics',
  kayak: 'Kayaks and paddles',
  apparel: 'Apparel',
  tackle_storage: 'Tackle storage',
  tools: 'Tools',
  waders: 'Waders & footwear',
  other: 'Other gear',
};

export function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category;
}

const PLACEHOLDER_PRODUCT_NAMES = new Set(['default title', 'default', '']);

function titleizeSlug(slug: string): string {
  return slug
    .split('-')
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

/**
 * Some single-variant Shopify listings never get a real product title set
 * beyond the store's default variant name, so `product_name`/`product.name`
 * comes through literally as "Default Title" (or empty) rather than the
 * real product -- every case observed in production so far still has the
 * real name embedded in the product slug (e.g.
 * "vendetta-ice-spinning-rod" -> "Vendetta Ice Spinning Rod"), so this
 * falls back to a titleized slug rather than showing the placeholder
 * verbatim. Display-layer patch only: the durable fix belongs upstream, in
 * the Shopify adapter/catalog layer that first resolves `title_raw`/
 * `model_key` (out of scope here -- flagged in HANDOFF).
 */
export function displayProductName(name: string, slug: string): string {
  // Some Shopify listings concatenate the default-variant name onto the
  // FRONT of the real product title instead of the title being exactly
  // "Default Title" (e.g. "Default Title Vendetta Ice Spinning Rod") --
  // strip that prefix before the exact-match placeholder check below.
  // Stripping first also matters for the slug fallback: the product slug
  // is derived from this SAME contaminated name upstream, so titleizing
  // it would reproduce the same prefix rather than fixing anything.
  const stripped = (name?.trim() ?? '').replace(/^default title\s+/i, '').trim();
  if (stripped && !PLACEHOLDER_PRODUCT_NAMES.has(stripped.toLowerCase())) return stripped;
  return titleizeSlug(slug.replace(/^default-title-/i, ''));
}

/**
 * Plain sentence naming what a deal's percentage is measured against, so the
 * number is never shown without its basis. Mirrors /how-we-verify/.
 */
export function discountReferenceCaption(deal: Deal): string {
  if (deal.lane === 'VERIFIED' && deal.reference) {
    switch (deal.reference.kind) {
      case 'OWN_HISTORY_MEDIAN_90D':
        return 'Compared with our 90-day typical price';
      case 'CROSS_RETAILER_NEW':
        return 'Compared with the lowest new price elsewhere';
      case 'DATA_API_HISTORY':
        return 'Compared with tracked price history';
    }
  }
  if (deal.lane === 'CLAIMED' && deal.claimed_reference) {
    const retailer = deal.retailer_name ?? deal.retailer_slug;
    switch (deal.claimed_reference.kind) {
      case 'MSRP':
        return `Compared with ${retailer}'s MSRP`;
      case 'WAS':
        return `Compared with ${retailer}'s "was" price`;
      case 'LIST':
        return `Compared with ${retailer}'s list price`;
    }
  }
  if (deal.lane === 'USED' && deal.reference) {
    return 'Compared with the current new price';
  }
  return '';
}

/**
 * Feed names sometimes arrive entirely in capitals. Title-case those, leaving
 * model codes and short words (XXL, SX) alone.
 */
export function tidyCaps(name: string): string {
  if (name !== name.toUpperCase()) return name;
  return name.replace(/(?<![A-Z0-9])(?:[A-Z][A-Z'\u2019]{3,}|TEE|HAT|CAP|ROD)(?![A-Z0-9])/g, (word) => word.charAt(0) + word.slice(1).toLowerCase());
}

export function formatDay(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return 'unknown date';
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}
