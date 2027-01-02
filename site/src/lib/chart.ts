// The shape of the small price chart: one price per checked day, drawn as steps.
import type { ProductHistoryPoint } from './types';

export interface Day {
  date: string;
  cents: number;
}

export const CHART = { width: 320, height: 80, pad: 4 };

/**
 * The vertical scale always spans at least this share of the high price. It is
 * the smallest markdown we list (30%), so a drop of that size fills the chart
 * and a 3% change moves a tenth of it. The scale does not start at zero, which
 * is why nothing is filled under the line.
 */
const MIN_RANGE = 0.3;

/** History mixes stores, so each day keeps the lowest price seen on it. */
export function dailyLow(history: ProductHistoryPoint[]): { days: Day[]; mixed: boolean } {
  const low = new Map<string, number>();
  for (const p of history) low.set(p.date, Math.min(p.price_cents, low.get(p.date) ?? Infinity));
  return {
    days: Array.from(low, ([date, cents]) => ({ date, cents })).sort((a, b) => a.date.localeCompare(b.date)),
    mixed: new Set(history.map((p) => `${p.retailer_slug} ${p.condition_group}`)).size > 1,
  };
}

const dayNumber = (date: string) => Date.parse(`${date}T00:00:00Z`) / 86_400_000;

/**
 * Each checked day is a flat step one day wide; consecutive days are joined by
 * a riser. A day we did not check is left blank.
 */
export function chartShape(days: Day[], reference?: number) {
  const prices = days.map((d) => d.cents);
  const high = Math.max(...prices);
  const low = Math.min(...prices);
  // A reference price (a store's "was") has to fit on the scale, but is never
  // reported as a price we saw.
  const ceiling = Math.max(high, reference ?? 0);
  const range = Math.max(ceiling - low, ceiling * MIN_RANGE);
  const top = (ceiling + low + range) / 2;

  const start = dayNumber(days[0].date);
  const span = dayNumber(days[days.length - 1].date) - start + 1;
  const { width, height, pad } = CHART;
  const x = (day: number) => +(pad + ((day - start) / span) * (width - pad * 2)).toFixed(1);
  const y = (cents: number) => +(pad + ((top - cents) / range) * (height - pad * 2)).toFixed(1);

  let gaps = false;
  /** The stretches with no check, for shading. */
  const blanks: { x: number; width: number }[] = [];
  const steps = days.map((d, i) => {
    const day = dayNumber(d.date);
    const joined = i > 0 && day - dayNumber(days[i - 1].date) === 1;
    if (i > 0 && !joined) {
      gaps = true;
      const from = x(dayNumber(days[i - 1].date) + 1);
      blanks.push({ x: from, width: +(x(day) - from).toFixed(1) });
    }
    return `${joined ? `V${y(d.cents)}` : `M${x(day)},${y(d.cents)}`} H${x(day + 1)}`;
  });

  return {
    path: steps.join(' '),
    high,
    low,
    first: days[0],
    last: days[days.length - 1],
    gaps,
    blanks,
    /** Days from the first check to the last, checked or not. */
    span,
    ...(reference !== undefined && { referenceY: y(reference) }),
  };
}
