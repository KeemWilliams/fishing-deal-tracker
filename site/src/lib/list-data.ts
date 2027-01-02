// The build-time data behind the list pages: one compact record per product.
// The pages render their first list from it and /list.json serves it.
import type { Item, ListData, Store, Tier, Basis } from '../scripts/list-logic';
import { buildCards, variantName, type Card } from './cards';
import { conditionGroup, evidence, listedAt } from './evidence';
import { loadDeals, loadMeta, loadProductPages, loadSecondTierDeals } from './feed';
import type { Deal, Product, RetailerMeta } from './types';

export function basisCode(deal: Deal): Basis {
  if (deal.lane === 'VERIFIED' && deal.reference) {
    if (deal.reference.kind === 'OWN_HISTORY_MEDIAN_90D') return 'own';
    if (deal.reference.kind === 'CROSS_RETAILER_NEW') return 'cross';
    if (deal.reference.kind === 'DATA_API_HISTORY') return 'api';
  }
  if (deal.lane === 'CLAIMED' && deal.claimed_reference) {
    return ({ MSRP: 'msrp', WAS: 'was', LIST: 'list' } as const)[deal.claimed_reference.kind] ?? '';
  }
  return deal.lane === 'USED' && deal.reference ? 'used' : '';
}

function toItem(card: Card, tier: Tier, products: Map<string, Product>, deals: Deal[]): Item {
  const { rep } = card;
  const used = rep.condition !== 'NEW';
  const product = products.get(card.slug);
  const history = product?.variants.find((v) => v.variant_pub_id === rep.variant_pub_id)?.history ?? [];
  const names = deals
    .filter((d) => d.product_slug === card.slug)
    .map((d) => variantName(d.variant_label))
    .filter((label) => label && !card.name.toLowerCase().includes(label.toLowerCase()));
  const terms = Array.from(new Set(names)).join(' ');
  const basis = basisCode(rep);
  const now = { retailer: rep.retailer_slug, condition: rep.condition, cents: rep.price_cents, checkedAt: rep.last_confirmed_at };
  // Only a store's own claimed price can be one we saw it list.
  const saw = (basis === 'list' || basis === 'was' || basis === 'msrp') && card.wasCents !== null
    ? listedAt(history, now, card.wasCents)
    : undefined;

  return {
    id: used ? `${card.slug}~used` : card.slug,
    tier,
    name: card.name,
    ...(card.brand && { brand: card.brand }),
    cat: card.category,
    ...(card.summary && { summary: card.summary }),
    stores: card.stores,
    price: card.priceCents,
    ...(card.wasCents !== null && { was: card.wasCents }),
    pct: card.pct,
    ...(card.from && { from: 1 as const }),
    ...(card.shipped && { shipped: 1 as const }),
    ...(card.soldOut && { sold: 1 as const }),
    ...(card.verified && { verified: 1 as const }),
    ...(basis && { basis }),
    checked: card.checkedAt,
    first: card.firstSeenAt,
    ...(card.image && { img: card.image }),
    ...(card.buyUrl && { url: card.buyUrl }),
    ...(product && {
      page: 1 as const,
      v: rep.variant_pub_id,
      g: conditionGroup(rep.condition),
      ...(rep.price_cents !== card.priceCents && { pc: rep.price_cents }),
    }),
    ...(terms && terms !== card.summary && { terms }),
    ev: evidence(history, now),
    ...(saw && { saw }),
  };
}

export function buildStores(retailers: RetailerMeta[], cards: Card[]): Store[] {
  const stores = new Map<string, Store>(
    retailers.map((r) => [
      r.slug,
      {
        slug: r.slug,
        name: r.name,
        ...(r.stale && { stale: 1 as const }),
        ...(r.last_successful_fetch_at && { checked: r.last_successful_fetch_at }),
      },
    ])
  );
  for (const { rep } of cards) {
    if (!stores.has(rep.retailer_slug)) {
      stores.set(rep.retailer_slug, { slug: rep.retailer_slug, name: rep.retailer_name ?? rep.retailer_slug });
    }
  }
  return Array.from(stores.values());
}

export function buildItems(top: Deal[], mid: Deal[], products: Product[]) {
  const bySlug = new Map(products.map((p) => [p.slug, p]));
  const cards = { top: buildCards(top), mid: buildCards(mid) };
  return {
    cards,
    items: [
      ...cards.top.map((c) => toItem(c, 'top', bySlug, top)),
      ...cards.mid.map((c) => toItem(c, 'mid', bySlug, mid)),
    ],
  };
}

export async function loadListData() {
  const meta = await loadMeta();
  const top = (await loadDeals()).deals.filter((d) => d.discount_pct >= 50);
  const second = await loadSecondTierDeals();
  const { cards, items } = buildItems(top, second?.deals ?? [], await loadProductPages());
  const data: ListData = {
    generated_at: meta.generated_at,
    stores: buildStores(meta.retailers, [...cards.top, ...cards.mid]),
    items,
  };
  return { meta, data, cards, midMissing: second === null };
}
