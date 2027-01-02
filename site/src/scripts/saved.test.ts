import { describe, expect, it } from 'vitest';
import { parseSaved, savedStore, FULL_MESSAGE, LIMIT, SAVED_KEY } from './saved';

const entry = { name: 'Reel', price: 2000, on: '2026-12-31T00:00:00Z' };
const memory = (start?: string) => {
  const data = new Map<string, string>(start === undefined ? [] : [[SAVED_KEY, start]]);
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), data };
};

describe('saved items', () => {
  it.each([null, '', 'nope', '[]', '"x"', '5', 'null'])('reads %s as nothing saved', (raw) => {
    expect(parseSaved(raw).size).toBe(0);
  });

  it('keeps good entries and drops bad ones', () => {
    const raw = JSON.stringify({ ok: entry, a: null, b: 'x', c: { ...entry, price: 'free' }, d: { ...entry, name: 5 } });
    expect(Array.from(parseSaved(raw).keys())).toEqual(['ok']);
  });

  it('is not confused by prototype names', () => {
    const saved = parseSaved(`{"__proto__":${JSON.stringify(entry)},"constructor":5}`);
    expect(saved.has('toString')).toBe(false);
    expect(({} as { name?: string }).name).toBeUndefined();
  });

  it('saves, removes and survives a reload', () => {
    const storage = memory();
    const saved = savedStore(() => storage);
    expect(saved.toggle('a', entry)).toEqual({ saved: true, kept: true });
    expect(savedStore(() => storage).has('a')).toBe(true);
    expect(saved.toggle('a', entry)).toEqual({ saved: false, kept: true });
    expect(savedStore(() => storage).size).toBe(0);
  });

  it('works for the visit when storage is blocked', () => {
    const saved = savedStore(() => {
      throw new Error('SecurityError');
    });
    expect(saved.toggle('a', entry)).toEqual({ saved: true, kept: false });
    expect(saved.toggle('b', entry)).toEqual({ saved: true, kept: false });
    expect(saved.size).toBe(2);
  });

  it('keeps earlier choices when storage is full', () => {
    const storage = memory(JSON.stringify({ old: entry }));
    storage.setItem = () => {
      throw new Error('QuotaExceededError');
    };
    const saved = savedStore(() => storage);
    saved.toggle('a', entry);
    saved.toggle('b', entry);
    expect(saved.entries().map(([id]) => id)).toEqual(['old', 'a', 'b']);
  });
});

describe('the saved limit', () => {
  const full = () => memory(JSON.stringify(Object.fromEntries(Array.from({ length: LIMIT }, (_, i) => [`i${i}`, entry]))));

  it('refuses the next item and keeps every earlier one', () => {
    const storage = full();
    const saved = savedStore(() => storage);
    expect(saved.toggle('one-more', entry)).toEqual({ saved: false, kept: true, full: true });
    expect(saved.has('one-more')).toBe(false);
    expect(savedStore(() => storage).size).toBe(LIMIT);
    expect(savedStore(() => storage).has('i0')).toBe(true);
    expect(FULL_MESSAGE).toContain('up to 500 items');
  });

  it('still removes, and then accepts again', () => {
    const storage = full();
    const saved = savedStore(() => storage);
    expect(saved.toggle('i0', entry).saved).toBe(false);
    expect(saved.toggle('one-more', entry).saved).toBe(true);
    expect(savedStore(() => storage).has('one-more')).toBe(true);
  });
});
