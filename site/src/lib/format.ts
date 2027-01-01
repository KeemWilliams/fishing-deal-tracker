import type { Category, Condition, Deal } from './types';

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

const CATEGORY_LABELS: Record<Category, string> = {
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
  return CATEGORY_LABELS[category as Category] ?? category;
}

// Position of each filter button. A Record, so a Category left out is a type error.
const CATEGORY_RANK: Record<Category, number> = {
  rod: 1,
  reel: 2,
  combo: 3,
  hard_bait: 4,
  soft_bait: 5,
  line: 6,
  terminal: 7,
  tackle_storage: 8,
  tools: 9,
  net: 10,
  electronics: 11,
  waders: 12,
  kayak: 13,
  apparel: 14,
  other: 16,
};

// A category the feed has and this build does not know still gets a button, before "other".
const rank = (category: Category) => CATEGORY_RANK[category] ?? 15;

/** The categories that have deals, each once, in button order. */
export function categoryButtons(present: Category[]): Category[] {
  return Array.from(new Set(present)).sort((a, b) => rank(a) - rank(b));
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

/** What today's discounts are measured against, worked out from the deals themselves. */
export function comparisonLine(deals: Deal[]): string | null {
  if (deals.length === 0) return null;
  const claimed = deals.filter((d) => d.lane === 'CLAIMED' && d.claimed_reference);
  if (claimed.length === 0) return 'Every discount shown today is measured against prices we recorded.';

  const present = new Set(claimed.map((d) => d.claimed_reference!.kind));
  const words = ([['LIST', 'list'], ['WAS', '"was"'], ['MSRP', 'MSRP']] as const)
    .filter(([kind]) => present.has(kind))
    .map(([, word]) => word);
  const last = words.pop();
  const against = `the store's own ${words.length ? `${words.join(', ')} or ` : ''}${last} price`;

  if (claimed.length === deals.length) {
    return `Every discount shown today is measured against ${against}. We have not confirmed that an item ever sold at that price.`;
  }
  const verb = claimed.length === 1 ? 'is' : 'are';
  return `${claimed.length} of ${deals.length} discounts shown today ${verb} measured against ${against}. The rest are measured against prices we recorded.`;
}
