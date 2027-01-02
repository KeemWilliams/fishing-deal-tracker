// The one place a timestamp becomes a calendar day. The export dates price
// history in America/New_York (observed_date_et), so the site does the same
// for everything it counts, compares or labels. Feed timestamps are UTC.
export const ZONE = 'America/New_York';

const parts = new Intl.DateTimeFormat('en-US', { timeZone: ZONE, year: 'numeric', month: '2-digit', day: '2-digit' });
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/** `YYYY-MM-DD` in New York, or null. A date with no time is already a day and is never shifted. */
export function easternDay(value: string): string | null {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  if (DATE_ONLY.test(value)) return value;
  const found = Object.fromEntries(parts.formatToParts(date).map((p) => [p.type, p.value]));
  return `${found.year}-${found.month}-${found.day}`;
}

/** "Jan 1", from a timestamp or a recorded day. */
export function dayLabel(value: string): string {
  const day = easternDay(value);
  if (!day) return 'unknown date';
  // `day` is a plain date by now, so it is printed as it is.
  return new Date(`${day}T00:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}
