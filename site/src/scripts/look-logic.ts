// The quick look's pure logic: reading a history file, the verdict, the price
// chart, option rows, share links. No DOM. Every feed, hash and stored value is
// untrusted, so all markup goes through esc() and links must be https.
import { CHART, chartShape, dailyLow } from '../lib/chart';
import { listingDays } from '../lib/evidence';
import type { Condition, ConditionGroup, ProductHistoryPoint } from '../lib/types';
import { day, esc, listedText, money, own, type Item, type Tier } from './list-logic';

export interface HistoryOffer {
  store: string;
  name: string;
  condition: Condition;
  price: number;
  url?: string;
  gone?: 1;
  storeOnly?: 1;
  /** Set when this offer is on a deal list: which one, the percent and the price to pay. */
  tier?: Tier;
  pct?: number;
  pay?: number;
}

export interface HistoryVariant {
  id: string;
  label: string;
  offers: HistoryOffer[];
  /** [date, store, condition group, cents] */
  history: [string, string, ConditionGroup, number][];
}

export interface HistoryFile {
  slug: string;
  variants: HistoryVariant[];
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const isPrice = (value: unknown): value is number => Number.isInteger(value) && (value as number) >= 0;
const text = (value: unknown) => (typeof value === 'string' ? value.slice(0, 300) : '');
const https = (url: unknown) => (typeof url === 'string' && url.startsWith('https://') ? url : null);

/** Keeps the rows that have the right shape and drops the rest. Throws if it is not a history file at all. */
export function readHistory(raw: unknown): HistoryFile {
  if (!isObject(raw) || !Array.isArray(raw.variants)) throw new Error('Not a history file');
  return {
    slug: text(raw.slug),
    variants: raw.variants.filter(isObject).map((v) => ({
      id: text(v.id),
      label: text(v.label) || 'Standard option',
      offers: (Array.isArray(v.offers) ? v.offers : []).filter(isObject).flatMap((o): HistoryOffer[] => {
        if (!isPrice(o.price)) return [];
        const url = https(o.url);
        return [
          {
            store: text(o.store),
            name: text(o.name) || text(o.store),
            condition: text(o.condition) as Condition,
            price: o.price,
            ...(url && { url }),
            ...(o.gone === 1 && { gone: 1 as const }),
            ...(o.storeOnly === 1 && { storeOnly: 1 as const }),
            ...((o.tier === 'top' || o.tier === 'mid') && isPrice(o.pct) && isPrice(o.pay) && { tier: o.tier, pct: o.pct, pay: o.pay }),
          },
        ];
      }),
      history: (Array.isArray(v.history) ? v.history : []).filter(
        (p): p is [string, string, ConditionGroup, number] =>
          Array.isArray(p) && typeof p[0] === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(p[0]) && !Number.isNaN(Date.parse(p[0])) && isPrice(p[3])
      ),
    })),
  };
}

export const slugOf = (item: Item) => item.id.replace(/~used$/, '');

// ---- Share links ----------------------------------------------------------

/** The item id in `#p=<id>`; null when the hash is about something else. */
export function idFromHash(hash: string): string | null {
  if (!hash.startsWith('#p=')) return null;
  try {
    return decodeURIComponent(hash.slice(3)).slice(0, 300);
  } catch {
    return '';
  }
}

export const hashFor = (id: string) => `#p=${encodeURIComponent(id)}`;

export const shareUrl = (origin: string, base: string, item: Item) =>
  `${origin}${base}${item.tier === 'mid' ? 'under-50/' : ''}${hashFor(item.id)}`;

// ---- Verdict --------------------------------------------------------------

export interface Verdict {
  tone: 'drop' | 'long' | 'plain';
  head: string;
  body: string;
}

/** Says only what our own checks of this store's price showed. */
export function verdict(item: Item): Verdict {
  const ev = item.ev;
  const price = money(item.price);
  // History holds prices before shipping.
  const story = (before: number, beforeDay: string, peak: number, peakDay: string) =>
    `${item.shipped ? 'Before shipping, it' : 'It'} was ${money(before)} on ${day(beforeDay)}, rose to ${money(peak)} ` +
    `(listed until ${day(peakDay)}), and is ${money(item.pc ?? item.price)} now.`;
  switch (ev[0]) {
    case 'r':
      return { tone: 'long', head: 'It rose, then came back down', body: `${story(ev[1], ev[2], ev[3], ev[4])} That is not a real step below where it was.` };
    case 'd':
      if (ev.length > 3) {
        const [, , , before, beforeDay, peak, peakDay] = ev as Extract<typeof ev, { length: 7 }>;
        return { tone: 'drop', head: 'Lower than before a price rise', body: story(before, beforeDay, peak, peakDay) };
      }
      return {
        tone: 'drop',
        head: 'We saw this price drop',
        // History holds the price before shipping, so no total is made up for the earlier day.
        body: item.shipped
          ? `Before shipping, it is ${money(ev[1])} lower than when we checked on ${day(ev[2])}.`
          : `It was ${money(item.price + ev[1])} on ${day(ev[2])} and is ${price} now.`,
      };
    case 'u':
      return { tone: 'long', head: 'It has been cheaper', body: 'We recorded a lower price than this one at the same store before.' };
    case 'l':
      return {
        tone: 'long',
        head: 'This has been the price for a while',
        body: `The price was the same on all ${ev[1]} days we checked. It may be the everyday price.`,
      };
    case 'f':
      return {
        tone: 'plain',
        head: 'No drop seen yet',
        body: `The price was the same on each of the ${ev[1]} days we checked. Too soon to say more.`,
      };
    case 'c':
      return {
        tone: 'long',
        head: 'Price changed since last check',
        body: `We recorded a different price after ${price} was checked. Confirm the price at the store.`,
      };
    case 'o':
      return { tone: 'plain', head: 'One day of history', body: 'We have checked this price on one day, so we cannot say whether it has moved.' };
    default:
      return { tone: 'plain', head: 'No price history yet', body: 'We have no recorded prices to compare this one with.' };
  }
}

export const verdictHtml = (item: Item) => {
  const v = verdict(item);
  return `<div class="verdict ${v.tone}"><b>${esc(v.head)}</b><p>${esc(v.body)}</p></div>`;
};

const REFERENCE: Record<string, { name: string; claim: string }> = {
  list: { name: 'store\u2019s list price', claim: 'is the store\u2019s list price. That is their claim; we have not confirmed it sold at that price.' },
  was: { name: 'store\u2019s \u201cwas\u201d price', claim: 'is the store\u2019s \u201cwas\u201d price. That is their claim; we have not confirmed it sold at that price.' },
  msrp: { name: 'store\u2019s MSRP', claim: 'is the MSRP the store shows. That is their claim; we have not confirmed it sold at that price.' },
  own: { name: 'our 90-day typical price', claim: 'is the typical price from our own checks over 90 days.' },
  cross: { name: 'lowest new price elsewhere', claim: 'is the lowest new price we found elsewhere.' },
  api: { name: 'tracked price history', claim: 'comes from tracked price history.' },
  used: { name: 'current new price', claim: 'is the current price new. This one is not new.' },
};

export const referenceOf = (item: Item) => (item.was && item.basis ? own(REFERENCE, item.basis) : undefined);

export const claimText = (item: Item) => {
  const reference = referenceOf(item);
  if (!reference) return '';
  // Where our own checks saw the store list it, say that and drop the caution.
  return item.saw
    ? `${money(item.was!)} is the ${reference.name}. ${listedText(item.saw)}`
    : `${money(item.was!)} ${reference.claim}`;
};

// ---- Chart ----------------------------------------------------------------

/** The card's own option, store and condition, one price per checked day. */
export function cardDays(item: Item, file: HistoryFile) {
  const variant = file.variants.find((v) => v.id === item.v);
  if (!variant || !item.g) return [];
  const history: ProductHistoryPoint[] = variant.history.map(([date, retailer_slug, condition_group, price_cents]) => ({
    date,
    retailer_slug,
    condition_group,
    price_cents,
  }));
  // listingDays reads a condition, so name one from the card's group.
  const condition: Condition = { NEW: 'NEW', OPEN_BOX: 'NEW_OPEN_BOX', REFURB: 'REFURBISHED', USED: 'USED_UNGRADED' }[item.g] as Condition;
  const { days } = listingDays(history, { retailer: item.stores[0], condition, cents: item.pc ?? item.price, checkedAt: item.checked });
  return dailyLow(Array.from(days, ([date, price_cents]) => ({ date, price_cents, retailer_slug: item.stores[0], condition_group: item.g! }))).days;
}

export interface ChartOptions {
  /** Unique on the page, for the shading pattern. */
  id: string;
  store: string;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

export function chartHtml(item: Item, file: HistoryFile, { id, store }: ChartOptions): string {
  const days = cardDays(item, file);
  if (days.length === 0) return '<p class="chart-none">We have no recorded prices for this option at this store yet.</p>';
  if (days.length === 1) {
    return (
      `<p class="chart-none" data-testid="one-day">One day recorded: <strong>${money(days[0].cents)}</strong> at ${esc(store)} on ${esc(day(days[0].date))}. ` +
      'A chart needs at least two checked days.</p>'
    );
  }
  const reference = referenceOf(item);
  const shape = chartShape(days, reference ? item.was : undefined);
  const missed = shape.span - days.length;
  const range = shape.low === shape.high ? money(shape.low) : `${money(shape.low)} to ${money(shape.high)}`;
  const label =
    `Price at ${store}: recorded on ${days.length} days from ${day(shape.first.date)} to ${day(shape.last.date)}, ${range}.` +
    (missed ? ` ${plural(missed, 'day')} in that time ${missed === 1 ? 'was' : 'were'} not checked.` : '') +
    (reference ? ` A dashed line marks the ${reference.name}, ${money(item.was!)}.` : '');
  const hatch = `hatch-${id.replace(/[^a-z0-9-]/gi, '')}`;

  return (
    '<figure class="chart">' +
    `<p class="chart-head"><span>We saw <b>${range}</b></span>` +
    (reference ? `<span>Dashed: ${esc(reference.name)} <b>${money(item.was!)}</b></span>` : '') +
    '</p>' +
    `<svg class="spark" viewBox="0 0 ${CHART.width} ${CHART.height}" preserveAspectRatio="none" role="img" aria-label="${esc(label)}">` +
    `<defs><pattern id="${hatch}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6"/><line x1="0" y1="0" x2="0" y2="6"/></pattern></defs>` +
    shape.blanks.map((b) => `<rect class="blank" x="${b.x}" y="0" width="${b.width}" height="${CHART.height}" fill="url(#${hatch})"/>`).join('') +
    (shape.referenceY !== undefined
      ? `<line class="wasline" x1="0" x2="${CHART.width}" y1="${shape.referenceY}" y2="${shape.referenceY}" vector-effect="non-scaling-stroke"/>`
      : '') +
    `<path class="seen" d="${shape.path}" vector-effect="non-scaling-stroke"/></svg>` +
    `<p class="chart-dates"><span>${esc(day(shape.first.date))}</span><span>${esc(day(shape.last.date))}</span></p>` +
    '<figcaption class="legend"><span><i class="key solid" aria-hidden="true"></i>Price we saw</span>' +
    (missed ? '<span><i class="key hatched" aria-hidden="true"></i>Not checked</span>' : '') +
    '</figcaption></figure>' +
    `<details class="days"><summary>Checked on ${days.length} of ${shape.span} days: show prices</summary>` +
    '<table><thead><tr><th scope="col">Date</th><th scope="col">Price</th></tr></thead><tbody>' +
    days
      .slice()
      .reverse()
      .map((d) => `<tr><td>${esc(day(d.date))}</td><td>${money(d.cents)}</td></tr>`)
      .join('') +
    '</tbody></table></details>'
  );
}

// ---- Options --------------------------------------------------------------

const SHOWN = 8;

/** The sizes and colours on the same list and condition as the card, cheapest buyable offer each. */
export function saleOptions(item: Item, file: HistoryFile) {
  const used = item.id.endsWith('~used');
  return file.variants.flatMap((variant) => {
    const own = variant.offers
      .filter((o) => o.tier === item.tier && (o.condition !== 'NEW') === used)
      .sort((a, b) => Number(!!a.gone) - Number(!!b.gone) || a.pay! - b.pay!);
    return own.length ? [{ label: variant.label, offer: own[0] }] : [];
  });
}

export function optionsHtml(item: Item, file: HistoryFile): string {
  const options = saleOptions(item, file).sort((a, b) => Number(!!a.offer.gone) - Number(!!b.offer.gone) || a.offer.pay! - b.offer.pay!);
  if (options.length === 0) return '';
  const rows = options.slice(0, SHOWN).map(({ label, offer }) => {
    const url = https(offer.url);
    const note = [offer.name, offer.gone ? 'Sold out' : offer.storeOnly ? 'In store only' : ''].filter(Boolean).join(' \u00b7 ');
    return (
      `<li><span class="o-name">${esc(label)}<small>${esc(note)}</small></span>` +
      `<span class="o-price"><strong>${money(offer.pay!)}</strong><small>${offer.pct}% off</small></span>` +
      (url && !offer.gone
        ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" aria-label="View ${esc(label)} at ${esc(offer.name)} (opens in a new tab)">` +
          '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><path d="M7 13 14 6M8 5.5h6.5V12"/></svg></a>'
        : '<span class="o-none"></span>') +
      '</li>'
    );
  });
  const more = options.length - SHOWN;
  return (
    `<h3>${options.length === 1 ? 'This option' : `${options.length} sizes and colours on sale`}</h3>` +
    `<ul class="options">${rows.join('')}</ul>` +
    (more > 0 ? `<p class="sub">${more} more on the full page.</p>` : '')
  );
}
