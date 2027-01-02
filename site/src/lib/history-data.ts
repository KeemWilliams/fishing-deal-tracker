// The per-product file the quick look fetches when it opens: every option with
// its offers and recorded prices, checked here before it is published.
import { variantName, type Tier } from './cards';
import { loadDeals, loadProductPages, loadSecondTierDeals } from './feed';
import { productOptions, type Option } from './product';
import { safeRetailerUrl } from './safe-url';
import type { Deal, Product } from './types';
import type { HistoryFile, HistoryOffer, HistoryVariant } from '../scripts/look-logic';

const isPrice = (cents: unknown): cents is number => Number.isInteger(cents) && (cents as number) >= 0;

function offers(option: Option, deals: { deal: Deal; tier: Tier }[]): HistoryOffer[] {
  return option.offers
    .filter((offer) => isPrice(offer.price_cents))
    .map((offer) => {
      const url = safeRetailerUrl(offer.url, offer.retailer_slug);
      // The deal that lists this store's price, if one does.
      const found = deals.find(
        ({ deal }) =>
          deal.variant_pub_id === option.id &&
          deal.retailer_slug === offer.retailer_slug &&
          deal.condition === offer.condition
      );
      return {
        store: offer.retailer_slug,
        name: offer.retailer_name ?? offer.retailer_slug,
        condition: offer.condition,
        price: offer.price_cents,
        ...(url && { url }),
        ...(offer.availability === 'OUT_OF_STOCK' && { gone: 1 as const }),
        ...(offer.availability === 'STORE_ONLY' && { storeOnly: 1 as const }),
        ...(found && {
          tier: found.tier,
          pct: Math.floor(found.deal.discount_pct),
          // What the card shows, which may include shipping.
          pay: found.deal.landed_price_cents ?? found.deal.price_cents,
        }),
      };
    });
}

export function historyFile(product: Product, top: Deal[], mid: Deal[]): HistoryFile {
  const { groups, rest } = productOptions(product, top, mid);
  const deals = [...top.map((deal) => ({ deal, tier: 'top' as Tier })), ...mid.map((deal) => ({ deal, tier: 'mid' as Tier }))];
  const variants = new Map<string, HistoryVariant>();
  for (const option of [...groups.flatMap((g) => g.options), ...rest]) {
    // One option can sit on both lists; it is listed once with all its offers.
    if (variants.has(option.id)) {
      const seen = variants.get(option.id)!;
      const have = new Set(seen.offers.map((o) => `${o.store} ${o.condition}`));
      seen.offers.push(...offers(option, deals).filter((o) => !have.has(`${o.store} ${o.condition}`)));
      continue;
    }
    variants.set(option.id, {
      id: option.id,
      label: variantName(option.label) || 'Standard option',
      offers: offers(option, deals),
      history: option.history
        .filter((p) => /^\d{4}-\d{2}-\d{2}$/.test(p.date) && isPrice(p.price_cents))
        .map((p) => [p.date, p.retailer_slug, p.condition_group, p.price_cents]),
    });
  }
  return { slug: product.slug, variants: Array.from(variants.values()) };
}

/** One entry per product page, which is what has a history file. */
export async function loadHistoryFiles() {
  const products = await loadProductPages();
  const bySlug = (deals: Deal[]) => {
    const map = new Map<string, Deal[]>();
    for (const deal of deals) map.set(deal.product_slug, [...(map.get(deal.product_slug) ?? []), deal]);
    return map;
  };
  const top = bySlug((await loadDeals()).deals.filter((d) => d.discount_pct >= 50));
  const mid = bySlug((await loadSecondTierDeals())?.deals ?? []);
  return products.map((product) => historyFile(product, top.get(product.slug) ?? [], mid.get(product.slug) ?? []));
}
