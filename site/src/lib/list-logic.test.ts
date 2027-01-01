// The list page's pure logic lives in a plain browser script, so the same file
// runs on the page and here.
import { describe, expect, it } from 'vitest';
import '../../public/scripts/list-logic.js';

type Filters = {
  q: string;
  cat: string;
  min: number;
  max: number;
  verified: boolean;
  sold: boolean;
  stores: string[];
};

const L = (globalThis as any).ListLogic;

const finds = (query: string, text: string) => L.matchesWords(L.indexWords(text), L.queryWords(query));

const filters = (over: Partial<Filters> = {}): Filters => ({
  q: '',
  cat: 'all',
  min: 50,
  max: Infinity,
  verified: false,
  sold: false,
  stores: [],
  ...over,
});
const names = { thornebros: 'Thorne Bros', rodlocker: 'Rod Locker' };

describe('search', () => {
  it('ignores apostrophes, case, accents and punctuation', () => {
    expect(finds('lews', "Lew's Mach Crush")).toBe(true);
    expect(finds('LEW\u2019S', 'Lews Mach Crush')).toBe(true);
    expect(finds('senor', 'Señor Frog')).toBe(true);
    expect(finds('chatterbait', 'Z-Man Chatter-Bait')).toBe(true);
    expect(finds('chatter bait', 'Z-Man Chatter-Bait')).toBe(true);
    expect(finds('xt2000', 'Reel XT-2000')).toBe(true);
  });

  it('matches at the start of a word only', () => {
    expect(finds('net', 'Magnet Keeper')).toBe(false);
    expect(finds('net', 'Landing Net')).toBe(true);
    expect(finds('spin', 'Spinning Reel')).toBe(true);
  });

  it('treats singular and plural alike', () => {
    expect(finds('reels', 'Spinning Reel')).toBe(true);
    expect(finds('reel', 'Reels')).toBe(true);
    expect(finds('flies', 'Dry Fly')).toBe(true);
    expect(finds('fly', 'Flies')).toBe(true);
    expect(finds('boxes', 'Tackle Box')).toBe(true);
    expect(finds('lures', 'Lure')).toBe(true);
    expect(finds('bass', 'Bass Jig')).toBe(true);
    expect(finds('ties', 'Tie')).toBe(true);
  });

  it('needs every word, and matches everything for an empty or punctuation query', () => {
    expect(finds('spinning reel', 'Spinning Rod')).toBe(false);
    expect(finds('  ', 'anything')).toBe(true);
    expect(finds("'-!", 'anything')).toBe(true);
  });

  it('names the category a search is asking for', () => {
    const intent = (q: string) => L.intentCategories(L.queryWords(q));
    expect(intent('rod')).toEqual(['rod']);
    expect(intent('Rods')).toEqual(['rod']);
    expect(intent('spinning reel')).toEqual(['reel']);
    expect(intent('lews')).toEqual([]);
    expect(intent('rod holder')).toEqual([]);
    expect(intent('bait')).toEqual(['hard_bait', 'soft_bait']);
    expect(intent('')).toEqual([]);
  });
});

describe('count line', () => {
  const line = (n: number, over: Partial<Filters> = {}, tier = 'top') => L.countLine(n, filters(over), tier, names);

  it('says the list when nothing is filtered', () => {
    expect(line(144)).toBe('144 products, 50% off or more');
    expect(line(296, { min: 30 }, 'mid')).toBe('296 products, 30 to 49% off');
  });

  it('reflects everything active', () => {
    expect(line(9, { cat: 'reel', min: 70 })).toBe('9 reels, 70% off or more');
    expect(line(1, { cat: 'rod', max: 10000, stores: ['thornebros'], q: 'lews' })).toBe(
      '1 rod, 50% off or more, under $100, at Thorne Bros, matching \u201clews\u201d'
    );
    expect(line(0, { min: 40, stores: ['thornebros', 'rodlocker'], verified: true, sold: true }, 'mid')).toBe(
      '0 products, 40 to 49% off, at 2 stores, with checked price history, including sold out'
    );
  });
});

describe('chips and empty advice', () => {
  const active = filters({ q: 'x', cat: 'reel', min: 60, max: 2500, verified: true, sold: true, stores: ['thornebros'] });

  it('has one removable chip per active filter', () => {
    expect(L.chips(active, 'top', names).map((c: any) => [c.key, c.label])).toEqual([
      ['q', 'Search: x'],
      ['cat', 'Reels'],
      ['min', '60% off or more'],
      ['max', 'Under $25'],
      ['verified', 'Checked price history'],
      ['sold', 'Including sold out'],
      ['store', 'Thorne Bros'],
    ]);
    expect(L.chips(filters(), 'top', names)).toEqual([]);
    expect(L.chips(filters({ min: 30 }), 'mid', names)).toEqual([]);
  });

  it('only advises about filters that are in use', () => {
    expect(L.emptyAdvice(filters({ q: 'zzz' }), 'top')).toBe('Check the spelling or use fewer words.');
    expect(L.emptyAdvice(filters({ cat: 'net', min: 70 }), 'top')).toBe('Try another category or a lower discount.');
    expect(L.emptyAdvice(filters({ max: 2500, stores: ['rodlocker'] }), 'top')).toBe('Try a higher price limit or more stores.');
    expect(L.emptyAdvice(filters(), 'top')).toBe('Check back after the next price check.');
  });
});
