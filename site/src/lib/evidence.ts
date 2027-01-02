// What the recorded price history says about the price on a card. It uses only
// the same store and condition as that price, so two stores are never compared
// as if one of them had changed.
import type { Evidence } from '../scripts/list-logic';
import { easternDay } from './day';
import type { Condition, ConditionGroup, ProductHistoryPoint } from './types';

/** A later price this far above an earlier one is a rise; a drop after one must be this far below it. */
export const MATERIAL = 0.05;
/** An unchanged price counts as long-standing from this many checked days. */
export const LONG_SAME_DAYS = 30;

export function conditionGroup(condition: Condition): ConditionGroup {
  if (condition === 'NEW') return 'NEW';
  if (condition === 'NEW_OPEN_BOX') return 'OPEN_BOX';
  if (condition === 'REFURBISHED') return 'REFURB';
  return 'USED';
}

export interface Current {
  retailer: string;
  condition: Condition;
  /** Item price without shipping, which is what history records. */
  cents: number;
  checkedAt: string;
}

/**
 * One price per checked day at the card's own store and condition, with the
 * card's price standing for the day it was checked. `moved` means a different
 * price was recorded after that check.
 */
export function listingDays(history: ProductHistoryPoint[], now: Current): { days: Map<string, number>; moved: boolean } {
  const group = conditionGroup(now.condition);
  const days = new Map<string, number>();
  for (const p of history) {
    if (p.retailer_slug !== now.retailer || p.condition_group !== group) continue;
    days.set(p.date, Math.min(p.price_cents, days.get(p.date) ?? Infinity));
  }
  if (days.size === 0) return { days, moved: false };

  // The New York day, as history is dated. An unreadable time matches no day.
  const today = easternDay(now.checkedAt) ?? '';
  // A different price recorded after the card's last check: the card's price is
  // not the latest we saw, so no direction can be claimed for it.
  if (Array.from(days).some(([date, cents]) => date > today && cents !== now.cents)) return { days, moved: true };
  // Otherwise the price on the card stands for the day it was checked.
  days.set(today, now.cents);
  return { days, moved: false };
}

export function evidence(history: ProductHistoryPoint[], now: Current): Evidence {
  const { days, moved } = listingDays(history, now);
  if (days.size === 0) return ['x'];
  if (moved) return ['c'];
  if (days.size < 2) return ['o'];

  const seen = Array.from(days).sort(([a], [b]) => a.localeCompare(b));
  // Cheaper at any time we looked rules out calling it a drop.
  if (seen.some(([, cents]) => cents < now.cents)) return ['u'];
  if (seen.every(([, cents]) => cents === now.cents)) return [days.size >= LONG_SAME_DAYS ? 'l' : 'f', days.size];
  return dropOrReturn(seen, now.cents);
}

type Seen = [date: string, cents: number];

/**
 * The drop rule, for a price that was higher before and never lower.
 *
 * "Earlier" is every checked day before the current run at today's price. The
 * usual earlier price is the median of those days (the lower one of two), so a
 * short spike cannot set it. A drop is measured from the lower of the usual
 * price and the last price before the current run. If the price had risen by
 * MATERIAL or more during the record, it is measured from the lower of the usual
 * price and the price before that rise, and counts only if today's price is
 * MATERIAL or more below it. Otherwise the price went up and came back: `r`.
 * Days not checked are not filled in.
 */
function dropOrReturn(seen: Seen[], now: number): Evidence {
  let start = seen.length;
  while (start > 0 && seen[start - 1][1] === now) start--;
  const earlier = seen.slice(0, start);
  const prices = earlier.map(([, cents]) => cents).sort((a, b) => a - b);
  const usual = prices[Math.floor((prices.length - 1) / 2)];

  // The lowest price that was later raised, and the highest it was raised to.
  let low: Seen | undefined;
  let rise: { before: Seen; peak: Seen } | undefined;
  for (const day of earlier) {
    if (!low || day[1] <= low[1]) low = day;
    else if (low[1] > day[1] * (1 - MATERIAL)) continue;
    else if (!rise || low[1] < rise.before[1]) rise = { before: low, peak: day };
    else if (day[1] >= rise.peak[1]) rise.peak = day;
  }

  const from = Math.min(usual, rise ? rise.before[1] : earlier[earlier.length - 1][1]);
  const counts = rise ? now <= from * (1 - MATERIAL) : from > now;
  if (counts) {
    const since = earlier.filter(([, cents]) => cents === from).at(-1)![0];
    return rise
      ? ['d', from - now, since, rise.before[1], rise.before[0], rise.peak[1], rise.peak[0]]
      : ['d', from - now, since];
  }
  // Without a material rise, name the highest earlier price and the last time it was at today's.
  const peak = rise?.peak ?? earlier.reduce((a, b) => (b[1] >= a[1] ? b : a));
  const before = rise?.before ?? earlier.filter(([, cents]) => cents === now).at(-1)!;
  return ['r', before[1], before[0], peak[1], peak[0]];
}

/** The days our checks saw this store list the item at `cents`: how many, first and last. */
export function listedAt(history: ProductHistoryPoint[], now: Current, cents: number): [number, string, string] | undefined {
  const dates = Array.from(listingDays(history, now).days)
    .filter(([, price]) => price === cents)
    .map(([date]) => date)
    .sort();
  return dates.length ? [dates.length, dates[0], dates[dates.length - 1]] : undefined;
}
