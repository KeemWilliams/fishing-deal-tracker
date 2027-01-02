import { describe, expect, it } from 'vitest';
import * as Q from './look-logic';
import type { Evidence, Item } from './list-logic';

const item = (extra: Partial<Item> = {}): Item => ({
  id: 'reel',
  tier: 'top',
  name: 'Reel',
  cat: 'reel',
  stores: ['rodlocker'],
  price: 2000,
  was: 4000,
  pct: 50,
  basis: 'list',
  checked: '2026-12-31T06:00:00Z',
  first: '2026-12-01T00:00:00Z',
  page: 1,
  v: 'a',
  g: 'NEW',
  ev: ['x'],
  ...extra,
});
const row = (date: string, cents: number, store = 'rodlocker', group = 'NEW') => [date, store, group, cents] as [string, string, 'NEW', number];
const file = (history: unknown[] = [], offers: unknown[] = []) =>
  Q.readHistory({ slug: 'reel', variants: [{ id: 'a', label: 'Size A', history, offers }] });
const chart = (history: unknown[], extra: Partial<Item> = {}) =>
  Q.chartHtml(item(extra), file(history), { id: 't', store: 'Rod Locker' });

describe('verdict', () => {
  const codes: Evidence[] = [['d', 500, '2026-12-01'], ['u'], ['l', 40], ['f', 5], ['c'], ['o'], ['x']];

  it.each(codes)('has its own wording for %s and never vouches for the was price', (...ev) => {
    const v = Q.verdict(item({ ev: ev as unknown as Evidence }));
    expect(v.head.length).toBeGreaterThan(0);
    expect(`${v.head} ${v.body}`).not.toMatch(/\$40|confirmed|real deal|guarantee|lowest ever|always/i);
  });

  it('gives a different heading to every code', () => {
    expect(new Set(codes.map((ev) => Q.verdict(item({ ev })).head)).size).toBe(codes.length);
  });

  it('states the earlier price we saw', () => {
    expect(Q.verdict(item({ ev: ['d', 500, '2026-12-01'] })).body).toBe('It was $25.00 on Dec 1 and is $20.00 now.');
  });

  it('does not make up an earlier total when the price includes shipping', () => {
    const body = Q.verdict(item({ ev: ['d', 500, '2026-12-01'], shipped: 1 })).body;
    expect(body).toContain('Before shipping, it is $5.00 lower');
    expect(body).not.toContain('$25.00');
  });

  it('calls a store claim a claim', () => {
    expect(Q.claimText(item())).toContain('their claim; we have not confirmed');
    expect(Q.claimText(item({ basis: '' }))).toBe('');
    expect(Q.claimText(item({ was: undefined }))).toBe('');
  });
});

describe('history file', () => {
  it('refuses something that is not one', () => {
    for (const raw of [null, 'x', [], {}, { variants: 'x' }]) expect(() => Q.readHistory(raw)).toThrow();
  });

  it('drops rows with the wrong shape and links that are not https', () => {
    const offer = (extra: object) => ({ store: 's', name: 'S', condition: 'NEW', price: 100, ...extra });
    const read = file(
      [null, 'x', ['<b>', 's', 'NEW', 1], ['2026-12-01', 's', 'NEW', -1], ['2026-12-01', 's', 'NEW', '5'], ['2026-99-99', 's', 'NEW', 5], row('2026-12-01', 5)],
      [null, offer({ price: 'free' }), offer({ url: 'javascript:alert(1)' }), offer({ tier: 'top', pct: '"><i>', pay: 1 })]
    ).variants[0];
    expect(read.history).toEqual([row('2026-12-01', 5)]);
    expect(read.offers).toHaveLength(2);
    expect(read.offers[0].url).toBeUndefined();
    expect(read.offers[1].tier).toBeUndefined();
  });

  it('escapes every feed string that reaches the panel', () => {
    const evil = '"><img src=x onerror=alert(1)>';
    const data = Q.readHistory({
      variants: [
        {
          id: 'a',
          label: evil,
          history: [row('2026-12-30', 2500), row('2026-12-31', 2000)],
          offers: [{ store: 'rodlocker', name: evil, condition: 'NEW', price: 2000, url: 'https://x.test/"><script>', tier: 'top', pct: 50, pay: 2000 }],
        },
      ],
    });
    const html = Q.optionsHtml(item(), data) + Q.chartHtml(item(), data, { id: '"><x', store: evil });
    expect(html).not.toContain('<img');
    expect(html).not.toContain('<script');
    expect(html).not.toContain('<x');
    expect(html).toContain('&#60;img');
    expect(Q.verdictHtml(item())).not.toContain('<img');
  });
});

describe('chart', () => {
  it('uses only the store, option and condition behind the price', () => {
    const history = [row('2026-12-29', 2500), row('2026-12-30', 100, 'other'), row('2026-12-30', 50, 'rodlocker', 'USED'), row('2026-12-31', 2000)];
    expect(Q.cardDays(item(), file(history))).toEqual([
      { date: '2026-12-29', cents: 2500 },
      { date: '2026-12-31', cents: 2000 },
    ]);
  });

  it('says so when there is nothing recorded for that listing', () => {
    expect(chart([row('2026-12-30', 100, 'other')])).toContain('no recorded prices');
    expect(Q.chartHtml(item({ v: 'missing' }), file([row('2026-12-31', 1)]), { id: 't', store: 'S' })).toContain('no recorded prices');
  });

  it('states one day of history and draws no line', () => {
    const html = chart([row('2026-12-31', 2000)]);
    expect(html).toContain('One day recorded: <strong>$20.00</strong>');
    expect(html).not.toContain('<svg');
  });

  it('shades gaps, explains them and gives the same facts as text', () => {
    const html = chart([row('2026-12-20', 2500), row('2026-12-31', 2000)]);
    expect(html).toContain('class="blank"');
    expect(html).toContain('Not checked');
    expect(html).toContain('recorded on 2 days from Dec 20 to Dec 31, $20.00 to $25.00. 10 days in that time were not checked.');
    expect(html).toContain('Checked on 2 of 12 days');
    expect(html).toContain('<td>Dec 20</td><td>$25.00</td>');
    expect(chart([row('2026-12-30', 2500), row('2026-12-31', 2000)])).not.toContain('class="blank"');
  });

  it('labels the dashed line as the store claim', () => {
    const html = chart([row('2026-12-30', 2500), row('2026-12-31', 2000)]);
    expect(html).toContain('Dashed: store\u2019s list price <b>$40.00</b>');
    expect(chart([row('2026-12-30', 2500), row('2026-12-31', 2000)], { basis: '' })).not.toContain('wasline');
  });
});

describe('options', () => {
  const offer = (pay: number, extra: object = {}) => ({ store: 'rodlocker', name: 'R', condition: 'NEW', price: pay, tier: 'top', pct: 50, pay, ...extra });
  const data = Q.readHistory({
    variants: [
      { id: 'a', label: 'A', history: [], offers: [offer(3000), offer(2000)] },
      { id: 'b', label: 'B', history: [], offers: [offer(100, { tier: 'mid' })] },
      { id: 'c', label: 'C', history: [], offers: [offer(100, { condition: 'USED_GOOD' })] },
      { id: 'd', label: 'D', history: [], offers: [{ store: 's', name: 'S', condition: 'NEW', price: 1 }] },
    ],
  });

  it('lists the cheapest offer of each option on the same list and condition', () => {
    expect(Q.saleOptions(item(), data).map((o) => [o.label, o.offer.pay])).toEqual([['A', 2000]]);
    expect(Q.saleOptions(item({ id: 'reel~used' }), data).map((o) => o.label)).toEqual(['C']);
    expect(Q.saleOptions(item({ tier: 'mid' }), data).map((o) => o.label)).toEqual(['B']);
  });
});

describe('share links', () => {
  it('round-trips an id and ignores other hashes', () => {
    expect(Q.idFromHash(Q.hashFor('a b~used/<>'))).toBe('a b~used/<>');
    expect(Q.idFromHash('#stores')).toBeNull();
    expect(Q.idFromHash('')).toBeNull();
  });

  it('treats a broken or huge hash as an unknown id', () => {
    expect(Q.idFromHash('#p=%E0%A4%A')).toBe('');
    expect(Q.idFromHash(`#p=${'a'.repeat(5000)}`)).toHaveLength(300);
  });

  it('points at the list the deal is on, without filters', () => {
    expect(Q.shareUrl('https://x.test', '/site/', item())).toBe('https://x.test/site/#p=reel');
    expect(Q.shareUrl('https://x.test', '/site/', item({ tier: 'mid' }))).toBe('https://x.test/site/under-50/#p=reel');
  });
});

describe('after a price rise', () => {
  const lower: Evidence = ['d', 883, '2026-10-30', 3000, '2026-10-30', 5250, '2026-11-18'];
  const back: Evidence = ['r', 2117, '2026-10-20', 5250, '2026-11-18'];

  it('states the earlier price, the rise and today', () => {
    const v = Q.verdict(item({ price: 2117, ev: lower }));
    expect(v).toMatchObject({ tone: 'drop', head: 'Lower than before a price rise' });
    expect(v.body).toBe('It was $30.00 on Oct 30, rose to $52.50 (listed until Nov 18), and is $21.17 now.');
  });

  it('gives a price that only came back no green verdict', () => {
    const v = Q.verdict(item({ price: 2117, ev: back }));
    expect(v.tone).toBe('long');
    expect(v.head).toBe('It rose, then came back down');
  });

  it('says we saw the was price listed, instead of doubting it', () => {
    const text = Q.claimText(item({ saw: [14, '2026-11-05', '2026-11-18'] }));
    expect(text).toBe('$40.00 is the store\u2019s list price. We saw it listed at that price on 14 days between Nov 5 and Nov 18.');
    expect(text).not.toMatch(/not confirmed|sold/);
    expect(Q.claimText(item())).toContain('we have not confirmed');
  });
});
