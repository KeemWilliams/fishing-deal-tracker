// The quick look: a panel beside the list on wide screens, a sheet or overlay
// below that. list.ts owns the list; this owns the dialog and its history entry.
import { formatAbsoluteTime, formatRelativeTime } from '../lib/format';
import { day, esc, money, own, CATEGORY_NAMES, type Item, type Store } from './list-logic';
import * as Q from './look-logic';
import { shareLink } from './share';

/** From here up the panel sits beside the list and the list stays usable. */
const DOCKED = '(min-width: 1200px)';

export interface Host {
  base: string;
  version: () => string;
  store: (slug: string) => Store | undefined;
  find: (id: string) => Item | undefined;
  /** The deals in the order on screen, for previous and next. */
  results: () => Item[];
  /** Makes sure the deal at this place is rendered. */
  reveal: (index: number) => void;
  /** The card's title link, or null when it is not on screen. */
  opener: (id: string) => HTMLElement | null;
  isSaved: (id: string) => boolean;
  toggleSave: (id: string) => void;
  /** Writes the list's address into the current history entry now. */
  persist: () => void;
  mark: () => void;
  /** A link named a deal that is not listed. */
  unknown: () => void;
}

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector<T>(selector)!;

export function quickLook(host: Host) {
  const dialog = $<HTMLDialogElement>('#look');
  const body = $('#look-body');
  const foot = $('#look-foot');
  const status = $('#look-status');
  const docked = matchMedia(DOCKED);
  const files = new Map<string, Promise<Q.HistoryFile>>();

  let current: Item | null = null;
  let openedFrom = '';
  /** Where the list was when the panel opened from it; null for a shared link. */
  let listY: number | null = null;
  /** Back has been asked for and has not happened yet. */
  let leaving = false;

  const id = () => current?.id ?? null;

  function say(message: string) {
    status.textContent = message;
  }

  function fetchHistory(slug: string): Promise<Q.HistoryFile> {
    let file = files.get(slug);
    if (!file) {
      const url = `${host.base}history/${encodeURIComponent(slug)}.json?v=${encodeURIComponent(host.version())}`;
      file = fetch(url, { signal: AbortSignal.timeout(12_000) }).then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return Q.readHistory(await res.json());
      });
      files.set(slug, file);
      // A failure is not cached, so Retry asks again.
      file.catch(() => files.delete(slug));
    }
    return file;
  }

  async function loadHistory(item: Item, retried = false) {
    const region = $('#look-history');
    const options = $('#look-options');
    if (!item.page) {
      region.innerHTML = '<p class="chart-none">No price history is published for this item.</p>';
      return;
    }
    region.setAttribute('aria-busy', 'true');
    region.innerHTML = '<p class="sr-only">Loading price history</p><div class="skeleton" aria-hidden="true"></div>';
    try {
      const file = await fetchHistory(Q.slugOf(item));
      if (current !== item) return;
      // chartHtml and optionsHtml escape every value from the file.
      region.innerHTML = Q.chartHtml(item, file, { id: 'look', store: storeName(item) });
      options.innerHTML = Q.optionsHtml(item, file);
    } catch (err) {
      console.error('History failed to load:', err);
      if (current !== item) return;
      region.innerHTML =
        '<div class="chart-error" role="alert"><p>The price history did not load.</p>' +
        '<button type="button" class="btn" id="look-retry" data-testid="look-retry">Try again</button></div>';
      const retry = $('#look-retry');
      retry.addEventListener('click', () => void loadHistory(item, true));
      if (retried) retry.focus();
    } finally {
      if (current === item) region.removeAttribute('aria-busy');
    }
    if (retried && current === item && !region.querySelector('#look-retry')) $('#look-title').focus();
  }

  const storeName = (item: Item) => host.store(item.stores[0])?.name ?? item.stores[0];

  function media(item: Item) {
    const source = host.opener(item.id)?.closest('li')?.querySelector('.np svg')?.outerHTML ?? '';
    const category = own(CATEGORY_NAMES, item.cat) ?? item.cat;
    const img = item.img?.startsWith('https://')
      ? `<img src="${esc(item.img)}" alt="" width="400" height="400" decoding="async" referrerpolicy="no-referrer">`
      : '';
    return (
      `<div class="media"><div class="np" aria-hidden="true">${source}<b>${esc(item.brand || category)}</b>` +
      `<span>No photo from store</span></div>${img}</div>`
    );
  }

  function content(item: Item) {
    const category = own(CATEGORY_NAMES, item.cat) ?? item.cat;
    const claim = Q.claimText(item);
    const reference = Q.referenceOf(item);
    body.innerHTML =
      media(item) +
      `<p class="sub">${esc([item.brand, category].filter(Boolean).join(' \u00b7 '))}</p>` +
      `<h2 id="look-title" tabindex="-1">${esc(item.name)}</h2>` +
      (item.summary ? `<p class="sub">${esc(item.summary)}</p>` : '') +
      `<p class="price">${item.from ? '<span class="from">From</span> ' : ''}<span class="now">${money(item.price)}</span>` +
      (item.was ? ` <s class="was"><span class="sr-only">was </span>${money(item.was)}</s>` : '') +
      (item.shipped ? ' <span class="was">shipped</span>' : '') +
      ` <span class="off-t">${esc(item.pct)}% off</span></p>` +
      (item.was
        ? `<svg class="meter" aria-hidden="true" width="100%" height="8"><rect class="off" width="100%" height="100%"/><rect class="pay" width="${((item.price / item.was) * 100).toFixed(1)}%" height="100%"/></svg>` +
          (reference
            ? `<p class="split"><span>You pay ${money(item.price)}</span><span>${money(item.was - item.price)} under the ${esc(reference.name)}</span></p>`
            : '')
        : '') +
      Q.verdictHtml(item) +
      (claim ? `<p class="claim">${esc(claim)}</p>` : '') +
      '<div id="look-history"></div><div id="look-options"></div>' +
      (item.page
        ? `<p><a class="full" href="${esc(`${host.base}p/${Q.slugOf(item)}/`)}" data-testid="look-full">Full details and price history</a></p>`
        : '');

    const store = host.store(item.stores[0]);
    const url = item.url?.startsWith('https://') ? item.url : null;
    const action = item.sold
      ? `<p class="unbuyable">Sold out at ${esc(storeName(item))}</p>`
      : url
        ? `<a class="btn primary" href="${esc(url)}" target="_blank" rel="noopener noreferrer" data-testid="look-store">View at ${esc(storeName(item))}<span class="sr-only"> (opens in a new tab)</span></a>`
        : '<p class="unbuyable">Link unavailable</p>';
    const checked = Number.isNaN(Date.parse(item.checked))
      ? 'Check time unknown'
      : `Last checked <time datetime="${esc(item.checked)}" title="${esc(formatAbsoluteTime(item.checked))}">${esc(day(item.checked))}</time> (${esc(formatRelativeTime(item.checked))})`;
    foot.innerHTML =
      action +
      `<p>${checked}${store?.stale ? '. The last check of this store failed, so confirm the price there' : ''}</p>`;
    body.scrollTop = 0;
    say('');
    $<HTMLInputElement>('#look-url').parentElement!.hidden = true;
    void loadHistory(item);
  }

  function controls() {
    if (!current) return;
    const list = host.results();
    const at = list.findIndex((i) => i.id === current!.id);
    $('#look-pos').textContent = at < 0 ? 'Quick look' : `${at + 1} of ${list.length}`;
    // aria-disabled, so the focused button does not drop focus at either end.
    $('#look-prev').setAttribute('aria-disabled', String(at <= 0));
    $('#look-next').setAttribute('aria-disabled', String(at < 0 || at >= list.length - 1));
    const save = $('#look-save');
    save.setAttribute('aria-pressed', String(host.isSaved(current.id)));
    save.setAttribute('aria-label', `Save ${current.name}`);
  }

  function present() {
    if (dialog.open) dialog.close();
    if (docked.matches) dialog.show();
    else dialog.showModal();
    document.body.classList.toggle('peek', docked.matches);
  }

  function show(item: Item) {
    const wasOpen = !!current;
    current = item;
    if (!wasOpen) {
      openedFrom = item.id;
      listY = history.state?.look ? scrollY : null;
      present();
    }
    content(item);
    controls();
    host.mark();
    $('#look-title').focus({ preventScroll: true });
  }

  function hide() {
    leaving = false;
    if (!current) return;
    const inside = dialog.contains(document.activeElement) || document.activeElement === document.body;
    current = null;
    dialog.close();
    document.body.classList.remove('peek');
    host.mark();
    // Closing puts the list back where it was, wherever stepping has taken it.
    const y = listY ?? scrollY;
    const back = () => {
      scrollTo({ top: y, behavior: 'instant' });
      history.scrollRestoration = 'auto';
    };
    back();
    requestAnimationFrame(back);
    if (inside) (host.opener(openedFrom) ?? $<HTMLElement>('#q')).focus({ preventScroll: true });
    host.persist();
  }

  /** From a card: a new history entry, so Back closes the panel. */
  function open(item: Item) {
    if (current) {
      history.replaceState(history.state, '', Q.hashFor(item.id));
      show(item);
      return;
    }
    host.persist();
    history.scrollRestoration = 'manual';
    history.pushState({ ...history.state, look: true }, '', `${location.pathname}${location.search}${Q.hashFor(item.id)}`);
    show(item);
  }

  /** Close button and Escape: the same as Back when we added the entry. */
  function dismiss() {
    if (leaving) return;
    if (history.state?.look) {
      leaving = true;
      history.back();
    } else {
      hide();
      history.replaceState(history.state, '', location.pathname + location.search);
    }
  }

  function step(by: number) {
    if (!current) return;
    const list = host.results();
    const at = list.findIndex((i) => i.id === current!.id);
    const item = at < 0 ? undefined : list[at + by];
    if (!item) return;
    host.reveal(at + by);
    const focused = document.activeElement as HTMLElement | null;
    history.replaceState(history.state, '', Q.hashFor(item.id));
    show(item);
    // Keep the keyboard on Previous or Next.
    if (focused?.closest('.look-head')) focused.focus();
    host.opener(item.id)?.closest('li')?.scrollIntoView({ block: 'nearest' });
    say(`${at + by + 1} of ${list.length}: ${item.name}`);
  }

  /** Follows the address: Back, Forward, a shared link or an edited hash. */
  function follow() {
    leaving = false;
    const wanted = Q.idFromHash(location.hash);
    if (wanted === null) return hide();
    const item = host.find(wanted);
    if (!item) {
      hide();
      history.replaceState({ ...history.state, look: false }, '', location.pathname + location.search);
      return host.unknown();
    }
    if (current?.id !== item.id) show(item);
  }

  async function share() {
    if (!current) return;
    const url = Q.shareUrl(location.origin, host.base, current);
    const field = $<HTMLInputElement>('#look-url');
    field.parentElement!.hidden = true;
    say('');
    const result = await shareLink(url, current.name);
    if (result === 'copied') say('Link copied');
    if (result === 'failed') {
      field.parentElement!.hidden = false;
      field.value = url;
      field.select();
      say('Could not copy. Select the link and copy it.');
    }
  }

  $('#look-prev').addEventListener('click', () => step(-1));
  $('#look-next').addEventListener('click', () => step(1));
  $('#look-share').addEventListener('click', () => void share());
  $('#look-save').addEventListener('click', () => {
    if (current) host.toggleSave(current.id);
  });
  $('#look-close').addEventListener('click', dismiss);
  dialog.addEventListener('cancel', (e) => {
    e.preventDefault();
    dismiss();
  });
  // Browsers may close a dialog on a second Escape without asking.
  dialog.addEventListener('close', () => {
    if (current && !dialog.open) dismiss();
  });
  document.addEventListener('keydown', (e) => {
    if (!current || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
    const target = e.target as HTMLElement;
    const typing = target.matches('input, select, textarea');
    if (e.key === 'Escape' && !typing && !document.querySelector('#sheet[open]')) {
      e.preventDefault();
      return dismiss();
    }
    if (!dialog.contains(target)) return;
    if (!typing && e.key === 'ArrowRight') step(1);
    else if (!typing && e.key === 'ArrowLeft') step(-1);
    else if (e.key === 'Tab' && !docked.matches) {
      // Keep Tab inside the overlay.
      const stops = Array.from(dialog.querySelectorAll<HTMLElement>('button, input, summary, a[href]')).filter(
        (el) => el.offsetParent !== null || el.getClientRects().length > 0
      );
      const edge = e.shiftKey ? stops[0] : stops.at(-1);
      if (document.activeElement !== edge) return;
      e.preventDefault();
      (e.shiftKey ? stops.at(-1) : stops[0])?.focus();
    }
  });
  docked.addEventListener('change', () => {
    if (!current) return;
    const focused = document.activeElement as HTMLElement | null;
    present();
    if (focused && dialog.contains(focused)) focused.focus();
  });
  addEventListener('popstate', follow);

  return { id, open, follow, say, refresh: controls, isOpen: () => !!current };
}
