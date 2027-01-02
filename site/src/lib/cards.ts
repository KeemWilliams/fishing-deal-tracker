// Turns per-variant feed deals into one card per product.
import type { Category, Deal } from './types';
import { categoryLabel, conditionLabel, discountReferenceCaption, displayProductName, tidyCaps } from './format';
import { safeImageUrl, safeRetailerUrl } from './safe-url';

export type Tier = 'top' | 'mid';

export interface Card {
  slug: string;
  name: string;
  brand: string | null;
  category: Category;
  summary: string;
  storeName: string;
  stores: string[];
  priceCents: number;
  wasCents: number | null;
  pct: number;
  from: boolean;
  shipped: boolean;
  basis: string;
  checkedAt: string;
  firstSeenAt: string;
  image: string | null;
  buyUrl: string | null;
  soldOut: boolean;
  verified: boolean;
  search: string;
  /** The deal the headline price, store and link come from. */
  rep: Deal;
}

export function knownBrand(brand: string | null | undefined): string | null {
  const value = brand?.trim();
  return value && value.toLowerCase() !== 'unknown' ? value : null;
}

export function variantName(label: string): string {
  return label.trim().toLowerCase() === 'default title' ? '' : label.trim();
}

const price = (deal: Deal) => deal.landed_price_cents ?? deal.price_cents;
const storeName = (deal: Deal) => deal.retailer_name ?? deal.retailer_slug;
const inStock = (deal: Deal) => deal.availability !== 'OUT_OF_STOCK';

/** Cheapest buyable variant, so the card's price, was and percent always agree. */
function representative(deals: Deal[]): Deal {
  return [...deals].sort(
    (a, b) => Number(inStock(b)) - Number(inStock(a)) || price(a) - price(b) || b.discount_pct - a.discount_pct
  )[0];
}

function toCard(deals: Deal[]): Card {
  const deal = representative(deals);
  const open = deals.filter(inStock);
  const listed = open.length > 0 ? open : deals;
  const name = tidyCaps(displayProductName(deal.product_name, deal.product_slug));
  const brand = knownBrand(deal.brand);
  // The store behind the price comes first: it is the one named and linked.
  const stores = Array.from(new Set([deal, ...listed].map((d) => d.retailer_slug)));
  const variants = new Set(listed.map((d) => d.variant_pub_id)).size;

  const label = variantName(deal.variant_label);
  const summary = [
    variants > 1 ? `${variants} options` : tidyCaps(label).toLowerCase() === name.toLowerCase() ? '' : label,
    deal.condition === 'NEW' ? '' : conditionLabel(deal.condition),
    deal.availability === 'STORE_ONLY' ? 'In store only' : '',
  ]
    .filter(Boolean)
    .join(' · ');

  const reference = deal.reference?.cents ?? deal.claimed_reference?.cents ?? null;
  const image = [deal, ...listed].map((d) => safeImageUrl(d.image_url)).find(Boolean) ?? null;

  return {
    rep: deal,
    slug: deal.product_slug,
    name,
    brand,
    category: deal.category,
    summary,
    storeName: storeName(deal),
    stores,
    priceCents: price(deal),
    wasCents: reference !== null && reference > price(deal) ? reference : null,
    pct: Math.floor(deal.discount_pct),
    from: new Set(listed.map(price)).size > 1,
    shipped: deal.landed_price_cents !== null && deal.landed_price_cents !== deal.price_cents,
    basis: discountReferenceCaption(deal),
    checkedAt: deal.last_confirmed_at,
    firstSeenAt: listed.map((d) => d.first_confirmed_at).sort()[0],
    image,
    buyUrl: safeRetailerUrl(deal.retailer_url, deal.retailer_slug),
    soldOut: open.length === 0,
    verified: deal.lane === 'VERIFIED',
    search: [
      name,
      brand ?? '',
      categoryLabel(deal.category),
      ...listed.map((d) => `${variantName(d.variant_label)} ${storeName(d)}`),
    ]
      .join(' ')
      .toLowerCase(),
  };
}

/** One card per product (new and used kept apart), in "Best first" order. */
export function buildCards(deals: Deal[]): Card[] {
  const groups = new Map<string, Deal[]>();
  for (const deal of deals) {
    const key = `${deal.product_slug}|${deal.condition === 'NEW' ? 'new' : 'used'}`;
    groups.set(key, [...(groups.get(key) ?? []), deal]);
  }
  return Array.from(groups.values(), toCard).sort(
    (a, b) => Number(a.soldOut) - Number(b.soldOut) || Number(b.verified) - Number(a.verified) || b.pct - a.pct
  );
}
