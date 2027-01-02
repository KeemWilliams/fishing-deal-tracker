// History is dated in America/New_York; every timestamp in the feed is UTC.
import { describe, expect, it } from 'vitest';
import { evidence, listingDays } from './evidence';
import { formatAbsoluteTime, formatDay } from './format';
import type { ProductHistoryPoint } from './types';
import { day, type Item } from '../scripts/list-logic';
import { cardDays, readHistory } from '../scripts/look-logic';

const point = (date: string, price_cents = 3000): ProductHistoryPoint => ({ date, retailer_slug: 'paddleva', condition_group: 'NEW', price_cents });
const at = (checkedAt: string) => ({ retailer: 'paddleva', condition: 'NEW' as const, cents: 3000, checkedAt });
/** The day the card's price is counted on. */
const today = (checkedAt: string) => Array.from(listingDays([point('2020-01-01')], at(checkedAt)).days.keys()).at(-1);
/** `n` consecutive recorded days ending Jan 1, checked at 7:33 PM Eastern that day. */
const evening = (n: number) =>
  evidence(
    Array.from({ length: n }, (_, i) => point(new Date(Date.UTC(2027, 0, 1 - i)).toISOString().slice(0, 10))),
    at('2027-01-02T00:33:00Z')
  );

describe('a check made in the evening Eastern time', () => {
  it('is one recorded day, not two', () => {
    expect(evening(1)).toEqual(['o']);
  });

  it('does not add a thirtieth day to twenty-nine', () => {
    expect(evening(29)).toEqual(['f', 29]);
  });

  it('does not add a day to the quick-look chart', () => {
    const file = readHistory({ variants: [{ id: 'a', history: [['2027-01-01', 'paddleva', 'NEW', 3000]], offers: [] }] });
    const item = { v: 'a', g: 'NEW', stores: ['paddleva'], price: 3000, checked: '2027-01-02T00:33:00Z' } as Item;
    expect(cardDays(item, file)).toEqual([{ date: '2027-01-01', cents: 3000 }]);
  });
});

describe('the New York day of a timestamp', () => {
  it.each([
    ['just before midnight in winter', '2027-01-15T04:59:59Z', '2027-01-14'],
    ['at midnight in winter', '2027-01-15T05:00:00Z', '2027-01-15'],
    ['just before midnight in summer', '2027-07-15T03:59:59Z', '2027-07-14'],
    ['at midnight in summer', '2027-07-15T04:00:00Z', '2027-07-15'],
    ['before the spring change, still winter time', '2027-03-14T04:30:00Z', '2027-03-13'],
    ['after the spring change, summer time', '2027-03-15T04:30:00Z', '2027-03-15'],
    ['before the autumn change, still summer time', '2027-11-07T03:59:59Z', '2027-11-06'],
    ['after the autumn change, winter time', '2027-11-08T04:30:00Z', '2027-11-07'],
    ['the last evening of the year', '2028-01-01T04:59:59Z', '2027-12-31'],
    ['the new year', '2028-01-01T05:00:00Z', '2028-01-01'],
    ['written with an offset', '2027-01-01T19:33:00-05:00', '2027-01-01'],
  ])('%s', (_, timestamp, expected) => {
    expect(today(timestamp)).toBe(expected);
  });

  it('labels timestamps and recorded days alike', () => {
    for (const label of [day, formatDay]) {
      expect(label('2027-01-02T00:33:00Z')).toBe('Jan 1');
      // Already a New York day: never shifted again.
      expect(label('2027-01-01')).toBe('Jan 1');
      expect(label('nonsense')).toBe('unknown date');
    }
  });

  it('gives clock times in Eastern time and says so', () => {
    expect(formatAbsoluteTime('2027-01-02T00:33:00Z')).toBe('Jan 1, 2027, 7:33 PM ET');
    expect(formatAbsoluteTime('2027-07-02T00:33:00Z')).toBe('Jul 1, 2027, 8:33 PM ET');
  });
});
