import { describe, expect, it } from 'vitest';
import { chartShape, dailyLow } from './chart';

const point = (date: string, price_cents: number, retailer_slug = 'rodlocker') => ({
  date,
  retailer_slug,
  condition_group: 'NEW' as const,
  price_cents,
});
const shape = (...points: [string, number][]) =>
  chartShape(dailyLow(points.map(([date, cents]) => point(date, cents))).days);
/** Every drawn coordinate: [command, numbers]. */
const commands = (path: string) =>
  Array.from(path.matchAll(/([MHV])([\d.]+)(?:,([\d.]+))?/g), (m) => [m[1], Number(m[2]), Number(m[3])] as const);
const heights = (path: string) => commands(path).flatMap(([c, a, b]) => (c === 'M' ? [b] : c === 'V' ? [a] : []));

describe('dailyLow', () => {
  it('keeps one price per day, the lowest, in date order', () => {
    const out = dailyLow([point('2026-12-30', 900), point('2026-12-29', 1000), point('2026-12-29', 800, 'powerpro')]);
    expect(out.days).toEqual([
      { date: '2026-12-29', cents: 800 },
      { date: '2026-12-30', cents: 900 },
    ]);
    expect(out.mixed).toBe(true);
    expect(dailyLow([point('2026-12-29', 1)]).mixed).toBe(false);
  });
});

describe('chartShape', () => {
  it('draws steps only, never a slope', () => {
    const { path } = shape(['2026-12-29', 1000], ['2026-12-30', 800], ['2026-12-31', 700]);
    expect(path).toMatch(/^M[\d.]+,[\d.]+ H[\d.]+ V[\d.]+ H[\d.]+ V[\d.]+ H[\d.]+$/);
  });

  it('leaves days we did not check blank', () => {
    const { path, gaps } = shape(['2026-12-20', 1000], ['2026-12-21', 900], ['2026-12-31', 900]);
    expect(gaps).toBe(true);
    const moves = commands(path).filter(([c]) => c === 'M');
    expect(moves).toHaveLength(2);
    // The line stops after Dec 21 (day 2 of 12) and starts again at Dec 31.
    const stop = commands(path).filter(([c]) => c === 'H')[1][1];
    expect(moves[1][1] - stop).toBeGreaterThan(200);
    expect(shape(['2026-12-30', 1000], ['2026-12-31', 900]).gaps).toBe(false);
  });

  it('makes a small change look small and a halving look big', () => {
    const drop = (to: number) => {
      const [a, b] = heights(shape(['2026-12-30', 1000], ['2026-12-31', to]).path);
      return (b - a) / 72; // share of the plot height
    };
    expect(drop(970)).toBeCloseTo(0.1, 1);
    expect(drop(500)).toBe(1);
  });

  it('reports the high, low, first and last', () => {
    expect(shape(['2026-12-29', 900], ['2026-12-30', 1200], ['2026-12-31', 1000])).toMatchObject({
      high: 1200,
      low: 900,
      first: { date: '2026-12-29', cents: 900 },
      last: { date: '2026-12-31', cents: 1000 },
    });
  });
});

describe('chart gaps and reference price', () => {
  it('shades exactly the days that were not checked', () => {
    const { blanks, span } = shape(['2026-12-20', 1000], ['2026-12-21', 900], ['2026-12-31', 900]);
    expect(span).toBe(12);
    expect(blanks).toHaveLength(1);
    // Nine of twelve days, on a 312 wide plot.
    expect(blanks[0].width).toBeCloseTo(234, 0);
  });

  it('fits a reference price on the scale without calling it a price we saw', () => {
    const { days } = dailyLow([point('2026-12-30', 1000), point('2026-12-31', 900)]);
    const out = chartShape(days, 4000);
    expect(out.high).toBe(1000);
    expect(out.referenceY).toBeGreaterThanOrEqual(4);
    expect(out.referenceY!).toBeLessThan(Math.min(...heights(out.path)));
    expect(chartShape(days).referenceY).toBeUndefined();
  });
});
