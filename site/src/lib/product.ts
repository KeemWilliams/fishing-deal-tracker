// Splits a product's variants into the ones on sale (per discount list) and the
// rest. A variant is a deal when its variant_pub_id is in deals.json or
// deals-30-49.json, which is also what the card counts.
import type { Deal, Product, ProductHistoryPoint, ProductOffer, ProductVariant } from './types';
import type { Tier } from './cards';
import { dailyLow } from './chart';

export interface Option {
  id: string;
  label: string;
  /** The deal that gives the headline price and percent; null at full price. */
  deal: Deal | null;
  offers: ProductOffer[];
  history: ProductHistoryPoint[];
  soldOut: boolean;
}

export interface DealGroup {
  tier: Tier;
  /** Buyable options, the same number the card shows. Counts all if none are buyable. */
  count: number;
  options: Option[];
}

const price = (deal: Deal) => deal.landed_price_cents ?? deal.price_cents;
const inStock = (deal: Deal) => deal.availability !== 'OUT_OF_STOCK';
const sameListing = (offer: ProductOffer, deal: Deal) =>
  offer.retailer_slug === deal.retailer_slug && offer.condition === deal.condition;

/** The file's offers, with each deal's own listing present and listed first. */
function offersFor(variant: ProductVariant | undefined, deals: Deal[]): ProductOffer[] {
  const offers = [...(variant?.offers ?? [])];
  for (const deal of [...deals].reverse()) {
    const at = offers.findIndex((offer) => sameListing(offer, deal));
    const own: ProductOffer =
      at >= 0
        ? { ...offers.splice(at, 1)[0], availability: deal.availability }
        : {
            retailer_slug: deal.retailer_slug,
            retailer_name: deal.retailer_name,
            url: deal.retailer_url,
            image_url: deal.image_url,
            condition: deal.condition,
            seller_name: deal.seller_name,
            seller_type: deal.seller_type,
            price_cents: deal.price_cents,
            shipping_cents: deal.shipping_cents,
            availability: deal.availability,
            on_clearance: true,
            observed_at: deal.last_confirmed_at,
          };
    offers.unshift(own);
  }
  return offers;
}

function dealGroup(tier: Tier, deals: Deal[], variants: Map<string, ProductVariant>): DealGroup | null {
  const byVariant = new Map<string, Deal[]>();
  for (const deal of deals) byVariant.set(deal.variant_pub_id, [...(byVariant.get(deal.variant_pub_id) ?? []), deal]);
  if (byVariant.size === 0) return null;

  const options: Option[] = Array.from(byVariant, ([id, own]) => {
    // Same pick as the card: buyable first, then cheapest, then biggest discount.
    own.sort((a, b) => Number(inStock(b)) - Number(inStock(a)) || price(a) - price(b) || b.discount_pct - a.discount_pct);
    const variant = variants.get(id);
    return {
      id,
      label: variant?.label ?? own[0].variant_label,
      deal: own[0],
      offers: offersFor(variant, own),
      history: variant?.history ?? [],
      soldOut: !own.some(inStock),
    };
  }).sort(
    (a, b) =>
      Number(a.soldOut) - Number(b.soldOut) ||
      b.deal!.discount_pct - a.deal!.discount_pct ||
      price(a.deal!) - price(b.deal!) ||
      a.label.localeCompare(b.label, 'en', { numeric: true })
  );

  return { tier, count: options.filter((o) => !o.soldOut).length || options.length, options };
}

export function productOptions(product: Product, top: Deal[], mid: Deal[]): { groups: DealGroup[]; rest: Option[] } {
  const variants = new Map(product.variants.map((v) => [v.variant_pub_id, v]));
  const groups = [dealGroup('top', top, variants), dealGroup('mid', mid, variants)].filter((g) => g !== null);
  const onSale = new Set([...top, ...mid].map((deal) => deal.variant_pub_id));
  const rest = product.variants
    .filter((v) => !onSale.has(v.variant_pub_id) && (v.offers.length > 0 || v.history.length > 0))
    .map((v) => ({
      id: v.variant_pub_id,
      label: v.label,
      deal: null,
      offers: v.offers,
      history: v.history,
      soldOut: v.offers.length > 0 && v.offers.every((o) => o.availability === 'OUT_OF_STOCK'),
    }))
    .sort((a, b) => Number(a.soldOut) - Number(b.soldOut));
  return { groups, rest };
}

/** A line needs two different days, and a daily price that moved between them. */
export function hasChart(history: ProductHistoryPoint[]): boolean {
  const { days } = dailyLow(history);
  return days.length >= 2 && new Set(days.map((d) => d.cents)).size > 1;
}

/** The price and first day checked, when two or more days all showed the same price. */
export function flatHistory(history: ProductHistoryPoint[]): { cents: number; since: string; mixed: boolean } | null {
  const { days, mixed } = dailyLow(history);
  if (days.length < 2 || new Set(days.map((d) => d.cents)).size > 1) return null;
  return { cents: days[0].cents, since: days[0].date, mixed };
}

/** Only a deal that beats every other one is called the best; a tie has none. */
export function hasBest(options: Option[]): boolean {
  const [first, ...others] = options.filter((o) => o.deal && !o.soldOut);
  if (!first || others.length === 0) return false;
  return others.every(
    (o) =>
      o.deal!.discount_pct < first.deal!.discount_pct ||
      (o.deal!.discount_pct === first.deal!.discount_pct && price(o.deal!) > price(first.deal!))
  );
}
