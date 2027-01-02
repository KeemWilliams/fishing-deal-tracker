// Saved items live in this browser only. Storage can be blocked, full or hold
// anything at all, and none of that may break a page.
export const SAVED_KEY = 'tackle-deals:saved';
export const LIMIT = 500;
export const FULL_MESSAGE = `You can save up to ${LIMIT} items. Remove one to save another.`;

export interface SavedItem {
  /** Kept so an item that is no longer listed can still be named. */
  name: string;
  price: number;
  /** When it was saved, ISO. */
  on: string;
}

export function parseSaved(raw: string | null): Map<string, SavedItem> {
  const saved = new Map<string, SavedItem>();
  let data: unknown;
  try {
    data = JSON.parse(raw ?? '');
  } catch {
    return saved;
  }
  if (typeof data !== 'object' || data === null || Array.isArray(data)) return saved;
  for (const [id, value] of Object.entries(data)) {
    const v = value as Partial<SavedItem> | null;
    if (!id || id.length > 300 || typeof v !== 'object' || v === null) continue;
    if (typeof v.name !== 'string' || !Number.isFinite(v.price) || typeof v.on !== 'string') continue;
    saved.set(id, { name: v.name.slice(0, 300), price: v.price!, on: v.on.slice(0, 30) });
    if (saved.size >= LIMIT) break;
  }
  return saved;
}

type Storage = Pick<globalThis.Storage, 'getItem' | 'setItem'>;

export function savedStore(storage: () => Storage = () => localStorage) {
  let items = new Map<string, SavedItem>();
  function load() {
    try {
      items = parseSaved(storage().getItem(SAVED_KEY));
    } catch {
      // Blocked: keep what this visit holds.
    }
  }
  load();
  return {
    load,
    has: (id: string) => items.has(id),
    entries: () => Array.from(items),
    get size() {
      return items.size;
    },
    /** Returns whether it is now saved, and whether the browser kept it. `full` means it was refused. */
    toggle(id: string, item: SavedItem): { saved: boolean; kept: boolean; full?: true } {
      load();
      // Refused rather than accepted and dropped on the next read, or evicting another.
      if (!items.has(id) && items.size >= LIMIT) return { saved: false, kept: true, full: true };
      const saved = !items.delete(id);
      if (saved) items.set(id, item);
      let kept = true;
      try {
        storage().setItem(SAVED_KEY, JSON.stringify(Object.fromEntries(items)));
      } catch {
        kept = false;
        // load() next time would lose this visit's choices.
        storage = () => {
          throw new Error('blocked');
        };
      }
      return { saved, kept };
    },
  };
}
