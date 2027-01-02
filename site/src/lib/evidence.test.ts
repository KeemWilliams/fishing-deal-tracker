import { describe, expect, it } from 'vitest';
import { evidence, listedAt, type Current } from './evidence';
import { evidenceText } from '../scripts/list-logic';
import type { ProductHistoryPoint } from './types';

const point = (date: string, price_cents: number, over: Partial<ProductHistoryPoint> = {}): ProductHistoryPoint => ({
  date,
  retailer_slug: 'rodlocker',
  condition_group: 'NEW',
  price_cents,
  ...over,
});
const now = (cents: number, checkedAt = '2027-01-01T12:00:00Z'): Current => ({
  retailer: 'rodlocker',
  condition: 'NEW',
  cents,
  checkedAt,
});
/** `n` checked days ending the day before `now`, all at one price. */
const sameFor = (n: number, cents: number) =>
  Array.from({ length: n }, (_, i) => point(new Date(Date.UTC(2026, 11, 31 - i)).toISOString().slice(0, 10), cents));
const say = (history: ProductHistoryPoint[], current: Current) => evidenceText(evidence(history, current));

describe('evidence from recorded history', () => {
  it('says nothing was recorded, or only one day', () => {
    expect(say([], now(900))).toBe('No price history yet');
    expect(say([point('2027-01-01', 900)], now(900))).toBe('One day of history');
  });

  it('names a drop from the last day the higher price was seen', () => {
    const history = [point('2026-10-01', 20000), point('2026-10-06', 19500), point('2026-11-01', 10000)];
    expect(say(history, now(10000))).toBe('Down $95.00 since Oct 6');
  });

  it('counts the price on the card as today\u2019s observation', () => {
    expect(say([point('2026-12-30', 1200)], now(900))).toBe('Down $3.00 since Dec 30');
    expect(say([point('2026-12-31', 900), point('2027-01-01', 1200)], now(900))).toBe('Same price, 2 days checked');
  });

  it('never calls it a drop when we saw it cheaper', () => {
    const history = [point('2026-10-01', 800), point('2026-11-01', 2000)];
    expect(say(history, now(900))).toBe('Was cheaper before');
  });

  it('claims no direction when a different price was recorded after the card was checked', () => {
    const history = [point('2026-12-30', 900), point('2027-01-01', 1960)];
    expect(say(history, now(900, '2026-12-31T08:00:00Z'))).toBe('Price changed since last check');
  });

  it('separates a short unchanged run from a long one', () => {
    expect(say(sameFor(2, 900), now(900, '2026-12-31T00:00:00Z'))).toBe('Same price, 2 days checked');
    expect(say(sameFor(29, 900), now(900, '2026-12-31T00:00:00Z'))).toBe('Same price, 29 days checked');
    expect(say(sameFor(88, 900), now(900, '2026-12-31T00:00:00Z'))).toBe('Same price, 88 days');
  });

  it('never compares another store or condition with this price', () => {
    const history = [
      point('2026-10-01', 5000, { retailer_slug: 'penn' }),
      point('2026-10-02', 5000, { condition_group: 'USED' }),
      point('2027-01-01', 900),
    ];
    expect(say(history, now(900))).toBe('One day of history');
  });
});

describe('the drop rule', () => {
  const day = (n: number) => new Date(Date.UTC(2026, 9, n)).toISOString().slice(0, 10);
  /** Consecutive runs of [days, cents], from Oct 1. The card shows the last price, checked on the last day. */
  const run = (...runs: [number, number][]) => {
    const history = runs.flatMap(([n, cents]) => Array<number>(n).fill(cents)).map((cents, i) => point(day(i + 1), cents));
    const last = history.at(-1)!;
    return { history, current: now(last.price_cents, `${last.date}T12:00:00Z`) };
  };
  const result = ({ history, current }: ReturnType<typeof run>) => evidence(history, current);

  it('steady, then a drop', () => {
    expect(result(run([10, 3000], [3, 2000]))).toEqual(['d', 1000, day(10)]);
  });

  it('a spike that comes back is not a drop', () => {
    const out = result(run([20, 2117], [3, 5250], [5, 2117]));
    expect(out).toEqual(['r', 2117, day(20), 5250, day(23)]);
    expect(evidenceText(out)).toBe('Rose, then came back down');
  });

  it('a long spike back to the old price is not a drop either', () => {
    expect(result(run([3, 2100], [40, 5200], [2, 2100]))[0]).toBe('r');
  });

  it('a spike, then lower than before, is measured from before the rise', () => {
    const out = result(run([30, 3000], [14, 5250], [10, 2117]));
    expect(out).toEqual(['d', 883, day(30), 3000, day(30), 5250, day(44)]);
    expect(evidenceText(out)).toBe('$8.83 less than before a rise');
  });

  it('a hair under the price before a rise does not count', () => {
    expect(result(run([30, 3000], [14, 5250], [10, 2999]))[0]).toBe('r');
  });

  it('a gradual decline is a drop from the last price', () => {
    expect(result(run([5, 5000], [5, 4500], [5, 4000], [5, 3500], [5, 3000]))).toEqual(['d', 500, day(20)]);
  });

  it('a wiggle under five percent is not a rise', () => {
    expect(result(run([20, 3000], [1, 3100], [3, 2000]))).toEqual(['d', 1000, day(20)]);
  });

  it('does not fill in days that were not checked', () => {
    // Two checks at the spike, weeks apart from the rest: the usual price is still the one before it.
    const history = [
      ...['2026-10-01', '2026-10-02', '2026-10-03'].map((d) => point(d, 3000)),
      point('2026-11-20', 5000),
      point('2026-12-20', 2500),
    ];
    expect(evidence(history, now(2500, '2026-12-20T12:00:00Z'))).toEqual(['d', 500, '2026-10-03', 3000, '2026-10-03', 5000, '2026-11-20']);
  });

  it('with one or two days, says only what was seen', () => {
    expect(result(run([1, 2000]))).toEqual(['o']);
    expect(result(run([1, 5000], [1, 2000]))).toEqual(['d', 3000, day(1)]);
    expect(result(run([2, 2000]))).toEqual(['f', 2]);
    expect(result(run([1, 2000], [1, 5000]))).toEqual(['u']);
  });

  it('finds the days we saw the store list a price, at this store only', () => {
    const { history, current } = run([2, 5250], [3, 2117]);
    history.push(point(day(3), 9999, { retailer_slug: 'penn' }));
    expect(listedAt(history, current, 5250)).toEqual([2, day(1), day(2)]);
    expect(listedAt(history, current, 9999)).toBeUndefined();
  });
});

describe('the thresholds, at their edges', () => {
  const ending = (n: number) => evidence(sameFor(n, 900), now(900, '2026-12-31T17:00:00Z'));

  it.each([
    [29, 'f'],
    [30, 'l'],
    [31, 'l'],
  ])('%i unchanged days is code %s', (n, code) => {
    expect(ending(n)).toEqual([code, n]);
  });

  /** One price per day from Dec 1; the card shows the last. */
  const code = (...prices: number[]) => {
    const history = prices.map((cents, i) => point(`2026-12-0${i + 1}`, cents));
    return evidence(history, now(prices.at(-1)!, `2026-12-0${prices.length}T17:00:00Z`))[0];
  };

  it('needs five percent below the price before a rise to call it a drop', () => {
    // 5% under $100.00 is $95.00.
    expect(code(10000, 10000, 20000, 9499)).toBe('d');
    expect(code(10000, 10000, 20000, 9500)).toBe('d');
    expect(code(10000, 10000, 20000, 9501)).toBe('r');
  });

  it('treats a step up of five percent or more as a rise', () => {
    // $95.00 to $100.00 is a rise, so $94.00 is measured from $95.00 and is not 5% under it.
    expect(code(9499, 10000, 9400)).toBe('r');
    expect(code(9500, 10000, 9400)).toBe('r');
    // A cent less of a step is not, so $94.00 is simply lower than before.
    expect(code(9501, 10000, 9400)).toBe('d');
  });
});
