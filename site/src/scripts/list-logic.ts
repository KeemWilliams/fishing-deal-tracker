// The list page's pure logic: filtering, counting, sorting, URL state, wording
// and card markup. No DOM. The build renders the first list with it, the
// browser (list.ts) re-renders with it and vitest runs it directly.
import { dayLabel } from '../lib/day';
import type { Category, ConditionGroup } from '../lib/types';

export type Tier = 'top' | 'mid';
export type SortKey = 'best' | 'save' | 'pct' | 'price' | 'new';
export type View = 'grid' | 'list';

/**
 * What our own checks showed for the price on the card. `d` dropped (cents,
 * last day at the price it is measured from; the rule is in lib/evidence.ts),
 * `r` rose and came back, `u` was cheaper before, `l` long unchanged and
 * `f` unchanged (days checked), `c` changed after the card's price was checked,
 * `o` one day only, `x` no history.
 */
export type Evidence =
  /** After a rise, also: price before it and that day, the peak and its last day. */
  | ['d', number, string]
  | ['d', number, string, number, string, number, string]
  /** Rose and came back: same four facts. */
  | ['r', number, string, number, string]
  | ['u'] | ['l', number] | ['f', number] | ['c'] | ['o'] | ['x'];

export type Basis = '' | 'list' | 'was' | 'msrp' | 'own' | 'cross' | 'api' | 'used';

/** One product on a list. False and empty values are left out to keep the file small. */
export interface Item {
  id: string;
  tier: Tier;
  name: string;
  brand?: string;
  cat: Category;
  summary?: string;
  /** The store the price and link belong to comes first. */
  stores: string[];
  price: number;
  was?: number;
  pct: number;
  from?: 1;
  shipped?: 1;
  sold?: 1;
  verified?: 1;
  basis?: Basis;
  checked: string;
  first: string;
  img?: string;
  url?: string;
  /** Set when the product has its own page at p/<slug>/; the slug is the id without "~used". */
  page?: 1;
  /** The option and condition the price belongs to, to pick its history. Only with `page`. */
  v?: string;
  g?: ConditionGroup;
  /** The price before shipping, which is what history records. Only when it differs. */
  pc?: number;
  /** Size and colour names, for search only. */
  terms?: string;
  ev: Evidence;
  /** Days we saw this store list the item at the "was" price: count, first, last. */
  saw?: [number, string, string];
}

export interface Store {
  slug: string;
  name: string;
  /** The last check of this store failed or is too old. */
  stale?: 1;
  checked?: string;
}

export interface ListData {
  generated_at: string;
  stores: Store[];
  items: Item[];
}

export interface Filters {
  q: string;
  cats: string[];
  stores: string[];
  brands: string[];
  /** Smallest and largest discount shown. */
  min: number;
  maxoff: number;
  /** Lowest price in cents (included) and the limit it must be under. */
  from: number;
  max: number;
  drop: boolean;
  /** Hide prices unchanged for 30 checked days or more. */
  flat: boolean;
  verified: boolean;
  sold: boolean;
}

export const PAGE = 48;
export const SORTS: readonly [SortKey, string][] = [
  ['best', 'Drops first'],
  ['save', 'Most money off'],
  ['pct', 'Biggest percent'],
  ['price', 'Lowest price'],
  ['new', 'Newest'],
];
/** Slider stops for the price, in dollars. The last stop means no limit. */
export const PRICE_STEPS = [0, 2, 3, 4, 5, 6, 8, 10, 12, 15, 18, 20, 25, 30, 40, 50, 60, 75, 100, 150, 200, 300, 500, 1000];
/** Ends of the discount slider. On the top list the upper end means no limit. */
export const OFF_LIMITS: Record<Tier, [number, number]> = { top: [50, 90], mid: [30, 49] };

export const floor = (tier: Tier) => OFF_LIMITS[tier][0];

export const defaults = (tier: Tier): Filters => ({
  q: '',
  cats: [],
  stores: [],
  brands: [],
  min: floor(tier),
  maxoff: Infinity,
  from: 0,
  max: Infinity,
  drop: false,
  flat: false,
  verified: false,
  sold: false,
});

// ---- Search -------------------------------------------------------------

const plain = (text: string) =>
  String(text)
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/['\u2019\u2018`\u00b4]/g, '');

const split = (text: string) => text.split(/[^a-z0-9]+/).filter(Boolean);

// Just enough that "reels" and "reel", "flies" and "fly" meet.
function stem(word: string): string {
  if (word.length > 4 && word.endsWith('ies')) return `${word.slice(0, -3)}y`;
  if (/(ches|shes|sses|xes)$/.test(word)) return word.slice(0, -2);
  if (word.length > 2 && word.endsWith('s') && !word.endsWith('ss')) return word.slice(0, -1);
  return word;
}

/** Every form a query word may start with: each word, its stem, and hyphenated words joined up. */
export function indexWords(text: string): string[] {
  const words = new Set<string>();
  for (const chunk of plain(text).split(/\s+/)) {
    const parts = split(chunk);
    if (parts.length > 1) parts.push(parts.join(''));
    for (const part of parts) words.add(part).add(stem(part));
  }
  return Array.from(words);
}

export const queryWords = (query: string) => split(plain(query)).map(stem);

export const matchesWords = (index: string[], words: string[]) =>
  words.every((word) => index.some((entry) => entry.startsWith(word)));

const HEADS: Record<string, string[]> = {
  rod: ['rod'],
  reel: ['reel'],
  combo: ['combo'],
  hard_bait: ['bait'],
  soft_bait: ['bait'],
  line: ['line'],
  terminal: ['terminal'],
  tackle_storage: ['storage'],
  tools: ['tool'],
  net: ['net'],
  electronics: ['electronic'],
  waders: ['wader', 'boot'],
  kayak: ['kayak', 'paddle'],
  apparel: ['apparel'],
};

/** "spinning reel" asks for reels: the last word names the thing wanted. */
export function intentCategories(words: string[]): string[] {
  const head = words[words.length - 1];
  return Object.keys(HEADS).filter((category) => HEADS[category].includes(head));
}

// ---- Matching, counting, sorting ----------------------------------------

export type Facet = 'cats' | 'stores' | 'brands' | 'off' | 'price' | 'drop' | 'flat';

export interface Entry {
  item: Item;
  words: string[];
  index: number;
}

export function entries(items: Item[], searchText: (item: Item) => string): Entry[] {
  return items.map((item, index) => ({ item, words: indexWords(searchText(item)), index }));
}

/** `skip` leaves one filter out, so its counts say what choosing an option would give. */
export function matches({ item, words }: Entry, f: Filters, wanted: string[], skip?: Facet): boolean {
  return (
    (skip === 'off' || (item.pct >= f.min && item.pct <= f.maxoff)) &&
    (skip === 'price' || (item.price >= f.from && item.price < f.max)) &&
    (skip === 'cats' || !f.cats.length || f.cats.includes(item.cat)) &&
    (skip === 'stores' || !f.stores.length || item.stores.some((s) => f.stores.includes(s))) &&
    (skip === 'brands' || !f.brands.length || (!!item.brand && f.brands.includes(item.brand))) &&
    (skip === 'drop' || !f.drop || item.ev[0] === 'd') &&
    (skip === 'flat' || !f.flat || item.ev[0] !== 'l') &&
    (!f.verified || !!item.verified) &&
    (f.sold || !item.sold) &&
    matchesWords(words, wanted)
  );
}

/** Products per value of one filter, given every other filter. */
export function facetCounts(list: Entry[], f: Filters, key: 'cats' | 'stores' | 'brands'): Map<string, number> {
  const wanted = queryWords(f.q);
  const counts = new Map<string, number>();
  for (const entry of list) {
    if (!matches(entry, f, wanted, key)) continue;
    const { item } = entry;
    const values = key === 'stores' ? item.stores : key === 'cats' ? [item.cat] : item.brand ? [item.brand] : [];
    for (const value of values) counts.set(value, (counts.get(value) ?? 0) + 1);
  }
  return counts;
}

export const priceBin = (cents: number) => {
  let i = 0;
  while (i < PRICE_STEPS.length - 2 && cents >= PRICE_STEPS[i + 1] * 100) i++;
  return i;
};

export function priceHistogram(list: Entry[], f: Filters): number[] {
  const wanted = queryWords(f.q);
  const bins: number[] = Array(PRICE_STEPS.length - 1).fill(0);
  for (const entry of list) if (matches(entry, f, wanted, 'price')) bins[priceBin(entry.item.price)]++;
  return bins;
}

export const discountBinSize = (tier: Tier) => (tier === 'top' ? 2 : 1);

export function discountHistogram(list: Entry[], f: Filters, tier: Tier): number[] {
  const [lo, hi] = OFF_LIMITS[tier];
  const size = discountBinSize(tier);
  const wanted = queryWords(f.q);
  const bins: number[] = Array(Math.ceil((hi - lo + (tier === 'mid' ? 1 : 0)) / size)).fill(0);
  for (const entry of list) {
    if (!matches(entry, f, wanted, 'off')) continue;
    bins[Math.max(0, Math.min(bins.length - 1, Math.floor((entry.item.pct - lo) / size)))]++;
  }
  return bins;
}

const saving = (item: Item) => (item.was ? item.was - item.price : 0);

const SORTERS: Record<SortKey, (a: Item, b: Item) => number> = {
  // Drops we saw ourselves first, prices that have sat for a month last.
  best: (a, b) =>
    Number(b.ev[0] === 'd') - Number(a.ev[0] === 'd') ||
    // A price that only came back from a rise ranks with one that never moved.
    Number(a.ev[0] === 'l' || a.ev[0] === 'r') - Number(b.ev[0] === 'l' || b.ev[0] === 'r') ||
    Number(!!b.verified) - Number(!!a.verified) ||
    b.pct - a.pct,
  save: (a, b) => saving(b) - saving(a),
  pct: (a, b) => b.pct - a.pct,
  price: (a, b) => a.price - b.price,
  new: (a, b) => b.first.localeCompare(a.first),
};

export const isSort = (value: string): value is SortKey => Object.hasOwn(SORTERS, value);

/** The matching products in order. Sold out goes last whatever the sort. */
export function select(list: Entry[], f: Filters, sort: SortKey): Item[] {
  const wanted = queryWords(f.q);
  // A search that names a category lists that category first under the default sort.
  const first = sort === 'best' ? intentCategories(wanted) : [];
  return list
    .filter((entry) => matches(entry, f, wanted))
    .sort(
      (a, b) =>
        Number(!!a.item.sold) - Number(!!b.item.sold) ||
        Number(first.includes(b.item.cat)) - Number(first.includes(a.item.cat)) ||
        SORTERS[sort](a.item, b.item) ||
        a.index - b.index
    )
    .map((entry) => entry.item);
}

// ---- URL state -----------------------------------------------------------

export interface State {
  f: Filters;
  sort: SortKey;
  view: View;
}

const number = (value: string | null): number | null => {
  const n = value === null || value.trim() === '' ? NaN : Number(value);
  return Number.isFinite(n) && n >= 0 ? n : null;
};

const many = (p: URLSearchParams, key: string) => Array.from(new Set(p.getAll(key).filter((v) => v && v !== 'all')));

export function readParams(p: URLSearchParams, tier: Tier): State {
  const [lo, hi] = OFF_LIMITS[tier];
  const clamp = (n: number) => Math.min(hi, Math.max(lo, Math.floor(n)));
  const min = number(p.get('min'));
  const maxoff = number(p.get('maxoff'));
  const from = number(p.get('from'));
  const max = number(p.get('max'));
  const sort = p.get('sort') ?? '';
  const f: Filters = {
    q: (p.get('q') ?? '').slice(0, 100),
    cats: many(p, 'cat'),
    stores: many(p, 'store'),
    brands: many(p, 'brand'),
    min: min === null ? lo : clamp(min),
    maxoff: maxoff === null || (tier === 'top' && maxoff >= hi) || maxoff >= 100 ? Infinity : clamp(maxoff),
    from: from === null ? 0 : Math.round(from * 100),
    max: !max ? Infinity : Math.round(max * 100),
    drop: p.has('drop'),
    flat: p.get('flat') === 'hide',
    verified: p.has('verified'),
    sold: p.has('sold'),
  };
  if (f.maxoff < f.min) f.maxoff = f.min;
  return { f, sort: isSort(sort) ? sort : 'best', view: p.get('view') === 'list' ? 'list' : 'grid' };
}

/** Defaults are left out. Without `discount`, the link suits the other list too. */
export function writeParams({ f, sort, view }: State, tier: Tier, discount = true): URLSearchParams {
  const p = new URLSearchParams();
  if (f.q.trim()) p.set('q', f.q.trim());
  f.cats.forEach((v) => p.append('cat', v));
  f.stores.forEach((v) => p.append('store', v));
  f.brands.forEach((v) => p.append('brand', v));
  if (discount && f.min > floor(tier)) p.set('min', String(f.min));
  if (discount && f.maxoff !== Infinity) p.set('maxoff', String(f.maxoff));
  if (f.from > 0) p.set('from', String(f.from / 100));
  if (f.max !== Infinity) p.set('max', String(f.max / 100));
  if (f.drop) p.set('drop', '1');
  if (f.flat) p.set('flat', 'hide');
  if (f.verified) p.set('verified', '1');
  if (f.sold) p.set('sold', '1');
  if (sort !== 'best') p.set('sort', sort);
  if (view !== 'grid') p.set('view', view);
  return p;
}

/** Drops category, store and brand values that name nothing listed, such as a mistyped address. */
export function knownFilters(f: Filters, known: Record<'cats' | 'stores' | 'brands', Set<string>>): Filters {
  return {
    ...f,
    cats: f.cats.filter((v) => known.cats.has(v)),
    stores: f.stores.filter((v) => known.stores.has(v)),
    brands: f.brands.filter((v) => known.brands.has(v)),
  };
}

// ---- Reading /list.json ---------------------------------------------------

const isText = (value: unknown) => typeof value === 'string';
const isNumber = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0;
const optional = (value: unknown, test: (v: unknown) => boolean) => value === undefined || test(value);
const tuple = (value: unknown, shape: string) =>
  Array.isArray(value) && value.length === shape.length && value.every((v, i) => (shape[i] === 'n' ? isNumber(v) : isText(v)));
/** What follows each evidence code: n a number, s text. */
const EVIDENCE_SHAPES: Record<Evidence[0], string[]> = {
  d: ['ns', 'nsnsns'], r: ['nsns'], l: ['n'], f: ['n'], u: [''], c: [''], o: [''], x: [''],
};

function isItem(raw: unknown): raw is Item {
  if (typeof raw !== 'object' || raw === null) return false;
  const i = raw as Record<string, unknown>;
  return (
    ['id', 'name', 'cat', 'checked', 'first'].every((key) => isText(i[key])) &&
    ['brand', 'summary', 'img', 'url', 'basis', 'terms', 'v', 'g'].every((key) => optional(i[key], isText)) &&
    (i.tier === 'top' || i.tier === 'mid') &&
    isNumber(i.price) &&
    isNumber(i.pct) &&
    optional(i.was, isNumber) &&
    optional(i.pc, isNumber) &&
    optional(i.saw, (v) => tuple(v, 'nss')) &&
    Array.isArray(i.stores) && i.stores.length > 0 && i.stores.every(isText) &&
    Array.isArray(i.ev) && (own(EVIDENCE_SHAPES, String(i.ev[0])) ?? []).some((shape) => tuple((i.ev as unknown[]).slice(1), shape))
  );
}

/** Keeps the well-formed records. Throws when there is nothing usable, so the served page stays. */
export function readList(raw: unknown): ListData {
  const data = raw as Partial<ListData> | null;
  if (!data || !Array.isArray(data.items) || !Array.isArray(data.stores)) throw new Error('Not a list file');
  const items = data.items.filter(isItem);
  if (data.items.length && !items.length) throw new Error('No readable items in the list file');
  return {
    generated_at: String(data.generated_at),
    stores: data.stores.filter((s) => !!s && isText(s.slug) && isText(s.name) && optional(s.checked, isText)),
    items,
  };
}

// ---- Wording -------------------------------------------------------------

const NOUNS: Record<string, [string, string]> = {
  all: ['product', 'products'],
  rod: ['rod', 'rods'],
  reel: ['reel', 'reels'],
  combo: ['combo', 'combos'],
  hard_bait: ['hard bait', 'hard baits'],
  soft_bait: ['soft bait', 'soft baits'],
  line: ['line product', 'line products'],
  terminal: ['terminal tackle item', 'terminal tackle items'],
  tackle_storage: ['storage item', 'storage items'],
  tools: ['tool', 'tools'],
  net: ['net', 'nets'],
  electronics: ['electronics item', 'electronics items'],
  waders: ['waders or footwear item', 'waders and footwear items'],
  kayak: ['kayak or paddle item', 'kayak and paddle items'],
  apparel: ['apparel item', 'apparel items'],
  other: ['other item', 'other items'],
};

export const CATEGORY_NAMES: Record<string, string> = {
  rod: 'Rods',
  reel: 'Reels',
  combo: 'Combos',
  hard_bait: 'Hard baits',
  soft_bait: 'Soft baits',
  line: 'Line',
  terminal: 'Terminal tackle',
  tackle_storage: 'Tackle storage',
  tools: 'Tools',
  net: 'Nets',
  electronics: 'Electronics',
  waders: 'Waders & footwear',
  kayak: 'Kayaks and paddles',
  apparel: 'Apparel',
  other: 'Other gear',
};
/** A lookup that never finds what objects inherit, such as `constructor`. Keys come from the address bar and the feed. */
export const own = <T>(map: Record<string, T>, key: string): T | undefined => (Object.hasOwn(map, key) ? map[key] : undefined);
const categoryName = (cat: string) => own(CATEGORY_NAMES, cat) ?? cat;

export const money = (cents: number) => (cents / 100).toLocaleString('en-US', { style: 'currency', currency: 'USD' });
const dollars = (cents: number) => (cents % 100 ? money(cents) : `$${cents / 100}`);

export const day = dayLabel;

export function discountPhrase(min: number, maxoff: number, tier: Tier): string {
  if (maxoff !== Infinity) return min === maxoff ? `${min}% off` : `${min} to ${maxoff}% off`;
  return tier === 'mid' ? `${min} to 49% off` : `${min}% off or more`;
}

export function pricePhrase(from: number, max: number): string {
  if (from > 0 && max !== Infinity) return `${dollars(from)} to under ${dollars(max)}`;
  if (from > 0) return `${dollars(from)} and up`;
  return max === Infinity ? 'any price' : `under ${dollars(max)}`;
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export function countLine(n: number, f: Filters, tier: Tier, storeNames: Record<string, string>): string {
  const noun = ((f.cats.length === 1 && own(NOUNS, f.cats[0])) || NOUNS.all)[n === 1 ? 0 : 1];
  const parts = [`${n} ${noun}`, discountPhrase(f.min, f.maxoff, tier)];
  if (f.from > 0 || f.max !== Infinity) parts.push(pricePhrase(f.from, f.max));
  if (f.cats.length > 1) parts.push(`in ${f.cats.length} categories`);
  if (f.stores.length === 1) parts.push(`at ${own(storeNames, f.stores[0]) || f.stores[0]}`);
  else if (f.stores.length) parts.push(`at ${f.stores.length} stores`);
  if (f.brands.length === 1) parts.push(`by ${f.brands[0]}`);
  else if (f.brands.length) parts.push(`from ${f.brands.length} brands`);
  if (queryWords(f.q).length) parts.push(`matching \u201c${f.q}\u201d`);
  if (f.drop) parts.push('with a price drop we saw');
  if (f.flat) parts.push('hiding long unchanged prices');
  if (f.verified) parts.push('with checked price history');
  if (f.sold) parts.push('including sold out');
  return parts.join(', ');
}

export interface Chip {
  key: 'q' | 'cat' | 'min' | 'max' | 'drop' | 'flat' | 'verified' | 'sold' | 'store' | 'brand';
  label: string;
  value?: string;
}

/** One entry per active filter, in the order they are shown. */
export function chips(f: Filters, tier: Tier, storeNames: Record<string, string>): Chip[] {
  const list: Chip[] = [];
  if (queryWords(f.q).length) list.push({ key: 'q', label: `Search: ${f.q}` });
  for (const value of f.cats) list.push({ key: 'cat', value, label: categoryName(value) });
  if (f.min > floor(tier) || f.maxoff !== Infinity) list.push({ key: 'min', label: discountPhrase(f.min, f.maxoff, tier) });
  if (f.from > 0 || f.max !== Infinity) list.push({ key: 'max', label: capital(pricePhrase(f.from, f.max)) });
  if (f.verified) list.push({ key: 'verified', label: 'Checked price history' });
  if (f.sold) list.push({ key: 'sold', label: 'Including sold out' });
  for (const value of f.stores) list.push({ key: 'store', value, label: own(storeNames, value) || value });
  for (const value of f.brands) list.push({ key: 'brand', value, label: value });
  if (f.drop) list.push({ key: 'drop', label: 'Price dropped' });
  if (f.flat) list.push({ key: 'flat', label: 'Hiding 30+ day prices' });
  return list;
}

export function without(f: Filters, chip: Chip, tier: Tier): Filters {
  const drop = (list: string[]) => list.filter((v) => v !== chip.value);
  switch (chip.key) {
    case 'q': return { ...f, q: '' };
    case 'cat': return { ...f, cats: drop(f.cats) };
    case 'store': return { ...f, stores: drop(f.stores) };
    case 'brand': return { ...f, brands: drop(f.brands) };
    case 'min': return { ...f, min: floor(tier), maxoff: Infinity };
    case 'max': return { ...f, from: 0, max: Infinity };
    default: return { ...f, [chip.key]: false };
  }
}

export function emptyAdvice(f: Filters, tier: Tier): string {
  const ideas = [
    f.cats.length > 0 && 'another category',
    (f.min > floor(tier) || f.maxoff !== Infinity) && 'a lower discount',
    f.max !== Infinity && 'a higher price limit',
    f.from > 0 && 'a lower starting price',
    f.stores.length > 0 && 'more stores',
    f.brands.length > 0 && 'more brands',
    f.drop && 'turning off the price drop filter',
    f.flat && 'showing long unchanged prices',
    f.verified && 'turning off checked price history',
  ].filter((idea): idea is string => !!idea);
  const last = ideas.pop();
  const rest = last ? (ideas.length ? `${ideas.join(', ')} or ${last}` : last) : '';
  if (queryWords(f.q).length) {
    return `Check the spelling or use fewer words.${rest ? ` You could also try ${rest}.` : ''}`;
  }
  return rest ? `Try ${rest}.` : 'Check back after the next price check.';
}

/** Only what the recorded days show. */
export function evidenceText(ev: Evidence): string {
  switch (ev[0]) {
    case 'd': return ev.length > 3 ? `${money(ev[1])} less than before a rise` : `Down ${money(ev[1])} since ${day(ev[2])}`;
    case 'r': return 'Rose, then came back down';
    case 'u': return 'Was cheaper before';
    case 'l': return `Same price, ${ev[1]} days`;
    case 'f': return `Same price, ${ev[1]} days checked`;
    case 'c': return 'Price changed since last check';
    case 'o': return 'One day of history';
    default: return 'No price history yet';
  }
}

const EVIDENCE_CLASS: Record<Evidence[0], string> = { d: 'drop', r: 'long', u: 'up', l: 'long', f: 'flat', c: 'long', o: 'new', x: 'new' };
// "flat" is the product page's unchanged-price line, so these keep their own names there.
export const evidenceClass = (ev: Evidence) => EVIDENCE_CLASS[ev[0]].replace('flat', 'same');

export function listedText([count, first, last]: [number, string, string]): string {
  return count === 1
    ? `We saw it listed at that price on ${day(first)}.`
    : `We saw it listed at that price on ${count} days between ${day(first)} and ${day(last)}.`;
}

const BASIS: Record<Basis, string> = {
  '': '',
  list: 'vs store\u2019s list price',
  was: 'vs store\u2019s \u201cwas\u201d price',
  msrp: 'vs store\u2019s MSRP',
  own: 'vs our 90-day typical price',
  cross: 'vs lowest new price elsewhere',
  api: 'vs tracked price history',
  used: 'vs current new price',
};

// ---- Markup --------------------------------------------------------------
// Every value from the feed goes through esc(); links must also be https.

export const esc = (value: unknown) =>
  String(value ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const https = (url: string | undefined) => (url && url.startsWith('https://') ? url : null);

const ICONS: Record<string, string> = {
  rod: '<path d="M6 42 42 6M9 39l3 3M12 36l3 3"/><circle cx="17" cy="35" r="3.5"/><path d="M42 6c1 8-2 12-3 20v6"/>',
  reel: '<circle cx="22" cy="27" r="13"/><circle cx="22" cy="27" r="4"/><path d="M18 14l2-7h10M22 27l14-10h6"/>',
  combo: '<path d="M6 42 42 6M42 6v18"/><circle cx="16" cy="38" r="6"/>',
  hard_bait: '<path d="M5 22c7-10 22-11 32-2l7-7v18l-7-7c-10 8-25 7-32-2z"/><circle cx="14" cy="21" r="1.5"/><path d="M19 28v6a3 3 0 1 0 5 0M31 28v6a3 3 0 1 0 5 0"/>',
  soft_bait: '<path d="M6 28c8-12 16 6 25-4 4-5 12-4 11 2-1 5-8 4-7 0M12 21l-3-7M18 22v-8"/>',
  line: '<circle cx="23" cy="24" r="16"/><circle cx="23" cy="24" r="6"/><path d="M23 13a11 11 0 0 1 11 11M39 24c4 6 2 12-1 18"/>',
  terminal: '<path d="M28 5v25a10 10 0 0 1-20 0v-5l6 6"/><circle cx="28" cy="5" r="2.5"/>',
  tackle_storage: '<rect x="6" y="15" width="36" height="26" rx="3"/><path d="M17 15v-5h14v5M6 25h36M21 25v5h6v-5"/>',
  tools: '<path d="M12 6l14 20-4 14M36 6 22 26l4 14"/><circle cx="24" cy="23" r="2"/>',
  net: '<ellipse cx="28" cy="17" rx="14" ry="11"/><path d="M19 26 7 43M19 11l18 12M37 11 19 23"/>',
  electronics: '<rect x="8" y="8" width="32" height="28" rx="3"/><path d="M13 28c6 0 6-9 12-9s5 5 10 5M19 36v6h10v-6"/>',
  waders: '<path d="M15 6h12v24l13 5c3 1 3 7-1 7H15z"/><path d="M15 13h12"/>',
};
ICONS.other = ICONS.terminal;
ICONS.kayak = ICONS.net;
ICONS.apparel = ICONS.waders;

const OUT = '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><path d="M7 13 14 6M8 5.5h6.5V12"/></svg>';
const NEW_TAB = 'target="_blank" rel="noopener noreferrer"';

export interface RenderOptions {
  base: string;
  stores: Record<string, Store>;
}

const storeName = (item: Item, o: RenderOptions) => own(o.stores, item.stores[0])?.name ?? item.stores[0];

function media(item: Item): string {
  const img = https(item.img);
  return (
    `<div class="media"><div class="np" aria-hidden="true"><svg viewBox="0 0 48 48">${own(ICONS, item.cat) ?? ICONS.other}</svg>` +
    `<b>${esc(item.brand || categoryName(item.cat))}</b><span>No photo from store</span></div>` +
    (img
      ? `<img src="${esc(img)}" alt="" width="400" height="400" loading="lazy" decoding="async" referrerpolicy="no-referrer">`
      : '') +
    '</div>'
  );
}

// The bar is the "was" price and the dark part is what you pay. Widths are SVG
// attributes, so the page needs no inline styles.
function meter(item: Item): string {
  if (!item.was) return '';
  const share = ((item.price / item.was) * 100).toFixed(1);
  return `<svg class="meter" aria-hidden="true" width="100%" height="5"><rect class="off" width="100%" height="100%"/><rect class="pay" width="${share}%" height="100%"/></svg>`;
}

const priceHtml = (item: Item) =>
  `<p class="price">${item.from ? '<span class="from">From</span> ' : ''}<span class="now">${money(item.price)}</span>` +
  (item.was ? ` <s class="was"><span class="sr-only">was </span>${money(item.was)}</s>` : '') +
  (item.shipped ? ' <span class="was">shipped</span>' : '') +
  '</p>';

const BOOKMARK = '<svg class="i" viewBox="0 0 20 20" aria-hidden="true"><path d="M5 3h10v14l-5-3.5L5 17z"/></svg>';

/** list.ts sets the pressed state; without scripts the button is hidden. */
const saveButton = (item: Item) =>
  `<button type="button" class="save needs-js" data-save="${esc(item.id)}" aria-pressed="false" ` +
  `aria-label="Save ${esc(item.name)}" data-testid="save">${BOOKMARK}</button>`;

function title(item: Item, o: RenderOptions): string {
  const url = https(item.url);
  const label = `<span class="t">${esc(item.name)}</span>`;
  // A plain click opens the quick look; modified clicks and no-JS follow the link.
  const open = `data-open="${esc(item.id)}" data-testid="deal-title"`;
  const link = item.page
    ? `<a href="${esc(`${o.base}p/${item.id.replace(/~used$/, '')}/`)}" title="${esc(item.name)}" ${open}>${label}</a>`
    : url
      ? `<a href="${esc(url)}" title="${esc(item.name)}" ${NEW_TAB} ${open}>${label}<span class="sr-only new-tab"> (opens in a new tab)</span></a>`
      : label;
  return `<h3 class="title">${link}</h3>`;
}

function go(item: Item, o: RenderOptions): string {
  const store = esc(storeName(item, o));
  const url = https(item.url);
  if (item.sold) return `<p class="go none"><span>Sold out at ${store}</span></p>`;
  if (!url) return `<p class="go none" data-testid="deal-outbound-link-unavailable"><span>Link unavailable</span></p>`;
  const more = item.stores.length - 1;
  return (
    `<a class="go" href="${esc(url)}" ${NEW_TAB} data-testid="deal-outbound-link">` +
    `<span><span class="sr-only">View at </span>${store}${more > 0 ? ` +${more} more` : ''}</span>${OUT}` +
    `<span class="sr-only">: ${esc(item.name)} (opens in a new tab)</span></a>`
  );
}

const evidence = (item: Item) => `<p class="ev ${EVIDENCE_CLASS[item.ev[0]]}">${esc(evidenceText(item.ev))}</p>`;

function behind(item: Item, o: RenderOptions): string {
  const store = own(o.stores, item.stores[0]);
  if (!store?.stale) return '';
  return `<p class="warn">Store check behind. ${store.checked ? `Last good check ${day(store.checked)}` : 'No good check yet'}</p>`;
}

const subline = (item: Item) => [item.brand, item.summary].filter(Boolean).join(' \u00b7 ') || categoryName(item.cat);

const attributes = (item: Item, kind: string) =>
  `class="${kind}${item.tier === 'mid' ? ' mid' : ''}${item.sold ? ' sold' : ''}" data-id="${esc(item.id)}" data-testid="deal-card"`;

export function cardHtml(item: Item, o: RenderOptions): string {
  return (
    `<li ${attributes(item, 'card')}>${media(item)}<span class="pct">${esc(item.pct)}% off</span>${saveButton(item)}` +
    `<div class="cb">${priceHtml(item)}${meter(item)}` +
    (item.basis && own(BASIS, item.basis) ? `<p class="basis">${own(BASIS, item.basis)}</p>` : '') +
    `${title(item, o)}<p class="sub">${esc(subline(item))}</p>${evidence(item)}${behind(item, o)}</div>${go(item, o)}</li>`
  );
}

export function rowHtml(item: Item, o: RenderOptions): string {
  const sub = [storeName(item, o), item.summary, item.basis && own(BASIS, item.basis), `Checked ${day(item.checked)}`];
  return (
    `<li ${attributes(item, 'row')}>${media(item)}<div class="rn">${title(item, o)}` +
    `<p class="sub">${esc(sub.filter(Boolean).join(' \u00b7 '))}</p>${evidence(item)}${behind(item, o)}</div>` +
    `<div class="meterwrap">${meter(item)}</div>${priceHtml(item)}` +
    `<span class="rp">${esc(item.pct)}%<span class="sr-only"> off</span></span>${saveButton(item)}${go(item, o)}</li>`
  );
}

export const searchText = (item: Item, stores: Record<string, Store>) =>
  [item.name, item.brand, categoryName(item.cat), item.summary, item.terms, ...item.stores.map((s) => own(stores, s)?.name ?? s)]
    .filter(Boolean)
    .join(' ');
