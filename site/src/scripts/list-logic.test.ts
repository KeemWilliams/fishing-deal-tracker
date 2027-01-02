import { describe, expect, it } from 'vitest';
import * as L from './list-logic';
import type { Item } from './list-logic';

const item = (id: string, over: Partial<Item> = {}): Item => ({
  id,
  tier: 'top',
  name: `Item ${id}`,
  cat: 'reel',
  stores: ['rodlocker'],
  price: 2000,
  was: 4000,
  pct: 50,
  checked: '2027-01-01T00:00:00Z',
  first: '2026-12-01T00:00:00Z',
  ev: ['f', 2],
  ...over,
});
const stores = { rodlocker: { slug: 'rodlocker', name: 'Rod Locker' }, penn: { slug: 'penn', name: 'Penn' } };
const options = { base: '/x/', stores };
const items = [
  item('a', { brand: 'Lew\u2019s', pct: 70, price: 500, was: 1700, ev: ['l', 88] }),
  item('b', { brand: 'Daiwa', cat: 'rod', pct: 55, price: 9000, was: 30000, ev: ['d', 9500, '2026-10-06'] }),
  item('c', { stores: ['penn'], pct: 60, price: 2500, first: '2026-12-31T00:00:00Z' }),
  item('d', { brand: 'Daiwa', pct: 88, price: 100, was: 900, sold: 1 }),
];
const list = L.entries(items, (i) => L.searchText(i, stores));
const f = (over: Partial<L.Filters> = {}) => ({ ...L.defaults('top'), ...over });
const ids = (over: Partial<L.Filters> = {}, sort: L.SortKey = 'best') => L.select(list, f(over), sort).map((i) => i.id);

describe('sorts', () => {
  it('puts drops first and long unchanged prices last by default', () => expect(ids()).toEqual(['b', 'c', 'a']));
  it('sorts by money off, percent, price and newest', () => {
    expect(ids({}, 'save')).toEqual(['b', 'c', 'a']);
    expect(ids({}, 'pct')).toEqual(['a', 'c', 'b']);
    expect(ids({}, 'price')).toEqual(['a', 'c', 'b']);
    expect(ids({}, 'new')[0]).toBe('c');
  });
  it('keeps sold out last and out unless asked for', () => {
    expect(ids({ sold: true }, 'pct').at(-1)).toBe('d');
    expect(ids()).not.toContain('d');
  });
});

describe('filters', () => {
  it('filters by discount range and by a price that must be under the limit', () => {
    expect(ids({ min: 56, maxoff: 65 })).toEqual(['c']);
    expect(ids({ max: 2500 })).toEqual(['a']);
    expect(ids({ from: 2500, max: 9001 })).toEqual(['b', 'c']);
  });
  it('filters by observed drop, long unchanged price, category, store and brand', () => {
    expect(ids({ drop: true })).toEqual(['b']);
    expect(ids({ flat: true })).toEqual(['b', 'c']);
    expect(ids({ cats: ['rod'] })).toEqual(['b']);
    expect(ids({ stores: ['penn'] })).toEqual(['c']);
    expect(ids({ brands: ['Daiwa', 'Lew\u2019s'] })).toEqual(['b', 'a']);
    expect(ids({ q: 'zzz' })).toEqual([]);
  });
});

describe('live counts', () => {
  it('counts each option with every other filter applied', () => {
    expect(Object.fromEntries(L.facetCounts(list, f({ cats: ['rod'] }), 'cats'))).toEqual({ reel: 2, rod: 1 });
    expect(Object.fromEntries(L.facetCounts(list, f({ cats: ['rod'] }), 'stores'))).toEqual({ rodlocker: 1 });
  });
  it('offers no option for a store with nothing on this list', () => {
    const counts = L.facetCounts(list, f(), 'stores');
    expect(counts.get('penn')).toBe(1);
    expect(counts.has('thornebros')).toBe(false);
  });
  it('leaves an unknown brand out of the brand filter but keeps the product listed', () => {
    expect([...L.facetCounts(list, f(), 'brands').keys()].sort()).toEqual(['Daiwa', 'Lew\u2019s']);
    expect(ids()).toContain('c');
  });
  it('fills the histograms from the other filters', () => {
    const price = L.priceHistogram(list, f({ max: 600 }));
    expect(price.reduce((a, b) => a + b)).toBe(3);
    expect(L.discountHistogram(list, f({ min: 70 }), 'top').reduce((a, b) => a + b)).toBe(3);
  });
});

describe('URL state', () => {
  const read = (query: string, tier: L.Tier = 'top') => L.readParams(new URLSearchParams(query), tier);

  it('still reads the links the site already publishes', () => {
    const { f: got, sort } = read('q=lews&cat=reel&store=penn&store=rodlocker&min=60&max=25&verified=1&sold=1&sort=save');
    expect(got).toMatchObject({ q: 'lews', cats: ['reel'], stores: ['penn', 'rodlocker'], min: 60, max: 2500, verified: true, sold: true });
    expect(sort).toBe('save');
  });
  it('round-trips every filter', () => {
    const query = 'q=x&cat=reel&cat=rod&store=penn&brand=Daiwa&min=60&maxoff=80&from=10&max=100&drop=1&flat=hide&sort=new&view=list';
    expect(L.writeParams(read(query), 'top').toString()).toBe(query);
  });
  it('writes nothing for the defaults and ignores junk', () => {
    expect(L.writeParams(read(''), 'top').toString()).toBe('');
    expect(L.writeParams(read('min=abc&max=-4&maxoff=&from=x&sort=zzz&view=q&cat=all'), 'top').toString()).toBe('');
    expect(read('min=10').f.min).toBe(50);
    expect(read('min=99', 'mid').f.min).toBe(49);
    expect(read('min=80&maxoff=60').f.maxoff).toBe(80);
  });
  it('leaves the discount range out of links to the other list', () => {
    expect(L.writeParams(read('min=60&maxoff=80&cat=reel'), 'top', false).toString()).toBe('cat=reel');
  });
});

describe('wording of the new filters', () => {
  it('describes ranges', () => {
    expect(L.discountPhrase(60, 70, 'top')).toBe('60 to 70% off');
    expect(L.pricePhrase(1000, 2500)).toBe('$10 to under $25');
    expect(L.pricePhrase(1000, Infinity)).toBe('$10 and up');
  });
  it('gives each brand and drop filter its own chip, and removes only that one', () => {
    const active = f({ brands: ['Daiwa', 'Penn'], drop: true });
    const chips = L.chips(active, 'top', {});
    expect(chips.map((c) => c.label)).toEqual(['Daiwa', 'Penn', 'Price dropped']);
    expect(L.without(active, chips[0], 'top').brands).toEqual(['Penn']);
    expect(L.without(active, chips[2], 'top').drop).toBe(false);
  });
});

describe('card markup', () => {
  const nasty = '<img src=x onerror=alert(1)>"\'';

  it('escapes every piece of feed text', () => {
    for (const html of [L.cardHtml, L.rowHtml].map((render) =>
      render(item('n', { name: nasty, brand: nasty, summary: nasty, stores: [nasty], url: 'https://rodlocker.com/"><script>' }), options)
    )) {
      expect(html).not.toContain('<img src=x');
      expect(html).not.toContain('<script');
    }
  });
  it('drops links and photos that are not https', () => {
    const html = L.cardHtml(item('n', { url: 'javascript:alert(1)', img: 'data:text/html,x' }), options);
    expect(html).not.toContain('javascript:');
    expect(html).not.toContain('<img');
    expect(html).toContain('Link unavailable');
  });
  it('draws the tile under every photo, and alone without one', () => {
    expect(L.cardHtml(item('n'), options)).toContain('No photo from store');
    expect(L.cardHtml(item('n'), options)).not.toContain('<img');
    expect(L.cardHtml(item('n', { img: 'https://cdn.shopify.com/a.jpg' }), options)).toMatch(/class="np".*loading="lazy"/);
  });
  it('has one unpressed save button in the card and the row, hidden without scripts', () => {
    for (const html of [L.cardHtml(item('n'), options), L.rowHtml(item('n'), options)]) {
      expect(html.match(/<button/g)).toHaveLength(1);
      expect(html).toContain('class="save needs-js" data-save="n" aria-pressed="false" aria-label="Save Item n"');
    }
  });
  it('keeps a real title link that the quick look can take over', () => {
    expect(L.cardHtml(item('a~used', { page: 1 }), options)).toMatch(/href="[^"]*p\/a\/"[^>]*data-open="a~used"/);
  });
  it('escapes a hostile id and name in the new attributes', () => {
    const html = L.cardHtml(item('"><img src=x onerror=1>', { name: '"><script>x</script>', url: 'https://rodlocker.com/x' }), options);
    expect(html).not.toContain('<script');
    expect(html).not.toContain('<img src=x');
  });
  it('warns when the store check is behind', () => {
    const behind = { base: '/', stores: { rodlocker: { slug: 'rodlocker', name: 'R', stale: 1 as const, checked: '2026-12-20T00:00:00Z' } } };
    expect(L.cardHtml(item('n'), behind)).toContain('Store check behind. Last good check Dec 19');
    expect(L.cardHtml(item('n'), options)).not.toContain('Store check behind');
  });
});

describe('a rise and return in the list', () => {
  const back = item('back', { pct: 90, ev: ['r', 100, '2026-10-01', 500, '2026-11-01'] });
  const drop = item('drop', { pct: 50, ev: ['d', 1, '2026-10-01'] });
  const flat = item('flat', { pct: 60, ev: ['f', 2] });
  const all = L.entries([back, drop, flat], (i) => i.name);

  it('is not counted by the drop filter and does not lead "Drops first"', () => {
    const order = (f: Partial<L.Filters>) => L.select(all, { ...L.defaults('top'), ...f }, 'best').map((i) => i.id);
    expect(order({})).toEqual(['drop', 'flat', 'back']);
    expect(order({ drop: true })).toEqual(['drop']);
  });

  it('says the same on the card and the compact row, without the green class', () => {
    for (const html of [L.cardHtml(back, options), L.rowHtml(back, options)]) {
      expect(html).toContain('<p class="ev long">Rose, then came back down</p>');
    }
  });
});

describe('values from the address bar', () => {
  const inherited = ['constructor', 'toString', '__proto__', 'hasOwnProperty'];

  it.each(inherited)('does not throw or resolve %s as a category, store or brand', (v) => {
    const f = { ...L.defaults('top'), cats: [v], stores: [v], brands: [v] };
    expect(L.countLine(2, { ...f, brands: [] }, 'top', {})).toBe(`2 products, 50% off or more, at ${v}`);
    for (const chip of L.chips(f, 'top', {})) expect(chip.label).toBe(v);
    expect(L.cardHtml(item('a', { cat: v as never, stores: [v], basis: v as never }), options)).not.toContain('function');
  });

  it('drops values that name nothing listed', () => {
    const f = { ...L.defaults('top'), cats: ['reel', 'toString'], stores: ['constructor'], brands: ['Daiwa', 'nope'] };
    const known = { cats: new Set(['reel']), stores: new Set(['rodlocker']), brands: new Set(['Daiwa']) };
    expect(L.knownFilters(f, known)).toMatchObject({ cats: ['reel'], stores: [], brands: ['Daiwa'] });
  });
});

describe('reading the list file', () => {
  const evil = '"><img src=x onerror=alert(1)>';
  const read = (items: unknown[]) => L.readList({ generated_at: 'x', stores: [], items });

  it('drops records whose numbers are not finite numbers', () => {
    const bad = [
      { pct: evil }, { pct: null }, { price: '5' }, { was: evil }, { pc: {} }, { saw: [evil, 'a', 'b'] },
      { ev: ['l', evil] }, { ev: ['d', 1] }, { ev: ['constructor'] }, { stores: [] },
    ].map((extra, i) => ({ ...item(`bad${i}`), ...extra }));
    expect(read([item('ok'), null, ...bad]).items.map((i) => i.id)).toEqual(['ok']);
  });

  it('refuses a file with nothing usable, so the served page stays', () => {
    for (const raw of [null, {}, { items: 'x', stores: [] }]) expect(() => L.readList(raw)).toThrow();
    expect(() => read([{ id: 1 }])).toThrow();
    expect(read([]).items).toEqual([]);
  });

  it('escapes the percent even if a bad one got through', () => {
    const hostile = item('a', { pct: evil as never });
    expect(L.cardHtml(hostile, options) + L.rowHtml(hostile, options)).not.toContain('<img src=x');
  });
});
