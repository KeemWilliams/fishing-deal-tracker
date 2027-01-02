// Search, filters, sort and layout for the list pages. The build has already
// listed every deal; once /list.json arrives this takes over the list.
import * as L from './list-logic';
import { quickLook } from './quick-look';
import { FULL_MESSAGE, savedStore } from './saved';

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
const $$ = <T extends Element = HTMLElement>(selector: string) => Array.from(document.querySelectorAll<T>(selector));

function start(app: HTMLElement) {
  const tier = app.dataset.tier as L.Tier;
  const base = app.dataset.base!;
  const grid = $('#grid');
  const form = $<HTMLFormElement>('#filters');
  const q = $<HTMLInputElement>('#q');
  const brandq = $<HTMLInputElement>('#brandq');
  const sheet = $<HTMLDialogElement>('#sheet');
  const side = $('#side');
  const sorts = $$<HTMLSelectElement>('[data-sort]');
  const [offLo, offHi, priceLo, priceHi] = ['off-lo', 'off-hi', 'price-lo', 'price-hi'].map((id) => $<HTMLInputElement>(`#${id}`));
  const lastStep = L.PRICE_STEPS.length - 1;
  const [offMin, offMax] = L.OFF_LIMITS[tier];

  let state = L.readParams(new URLSearchParams(location.search), tier);
  // Kept in the history entry, so coming Back shows the same cards in the same place.
  let shown: number = history.state?.shown || L.PAGE;
  let list: L.Entry[] = [];
  let other: L.Entry[] = [];
  let storeNames: Record<string, string> = {};
  let options: L.RenderOptions;
  let updated = '';
  const built = new Map<string, Element>();
  const saved = savedStore();
  /** The saved view covers both lists; it is part of the address as saved=1. */
  let savedView = new URLSearchParams(location.search).has('saved');
  const byId = new Map<string, L.Item>();

  /** What is being listed: this page's deals, or the saved ones from either list. */
  function pool(): L.Entry[] {
    if (!savedView) return list;
    const seen = new Set<string>();
    return [...list, ...other].filter(({ item }) => {
      if (!saved.has(item.id) || seen.has(item.id)) return false;
      seen.add(item.id);
      return true;
    });
  }
  // Discount limits belong to one list, and a saved item shows even when sold out.
  const filters = (): L.Filters => (savedView ? { ...state.f, min: 0, maxoff: Infinity, sold: true } : state.f);
  const results = () => L.select(pool(), filters(), state.sort);

  const markSaved = (button: HTMLElement) =>
    button.setAttribute('aria-pressed', String(saved.has(button.dataset.save!)));

  function node(item: L.Item): Element {
    const key = `${state.view}|${item.id}|${item.tier}`;
    let found = built.get(key);
    if (!found) {
      const template = document.createElement('template');
      // cardHtml and rowHtml escape every feed value.
      template.innerHTML = state.view === 'list' ? L.rowHtml(item, options) : L.cardHtml(item, options);
      found = template.content.firstElementChild!;
      built.set(key, found);
    }
    // Cached nodes may be out of date with what has been saved since.
    const button = found.querySelector<HTMLElement>('[data-save]');
    if (button) markSaved(button);
    found.classList.toggle('sel', item.id === look.id());
    return found;
  }

  // The cards the build listed, to fall back on.
  const served = Array.from(grid.children);
  /** Something threw while drawing: the page is back to its plain, working form. */
  let broken = false;

  function plainPage(err: unknown) {
    console.error('The list could not be drawn:', err);
    broken = true;
    // Without these classes the controls that need scripts are hidden.
    document.documentElement.classList.remove('js', 'ready');
    app.classList.remove('saved-view');
    grid.classList.remove('list');
    grid.replaceChildren(...served);
    for (const id of ['#no-match', '#more-row', '#chips', '#cross', '#gone']) $(id).hidden = true;
    if (sheet.open) sheet.close();
    $('#load-error').hidden = false;
  }

  function render(keepShown = false) {
    if (broken) return;
    try {
      draw(keepShown);
    } catch (err) {
      plainPage(err);
    }
  }

  function draw(keepShown: boolean) {
    if (!keepShown) shown = L.PAGE;
    const { view } = state;
    const f = filters();
    const found = results();
    const n = found.length;

    app.classList.toggle('saved-view', savedView);
    grid.classList.toggle('list', view === 'list');
    grid.replaceChildren(...found.slice(0, shown).map(node));

    const line = L.countLine(n, f, tier, storeNames);
    const [head, ...rest] = line.split(', ');
    $('#count').innerHTML = savedView
      ? `<strong>${n}</strong> saved<span class="upd">, from both lists</span>`
      : `<strong>${n}</strong> ${L.esc(head.slice(String(n).length + 1))}` +
        `<span class="sr-only">, ${L.esc(rest.join(', '))}</span><span class="upd"> \u00b7 checked ${L.esc(updated)}</span>`;

    const gone = renderSaved();
    const nothingSaved = savedView && !pool().length;
    $('#no-match').hidden = n > 0 || (nothingSaved && gone > 0);
    $('#no-match h2').textContent = nothingSaved ? 'Nothing saved yet' : 'Nothing matches';
    $('#no-match-advice').textContent = nothingSaved
      ? 'Use the bookmark on any deal. Saved items stay in this browser only; there is no account.'
      : L.emptyAdvice(f, tier);
    $('#clear').textContent = nothingSaved ? 'Back to deals' : 'Clear search and filters';
    $('#more-row').hidden = n <= shown;
    $('#more').textContent = `Show ${Math.min(L.PAGE, n - shown)} more (${n - shown} left)`;
    $('#apply').textContent = `Show ${n} ${n === 1 ? 'product' : 'products'}`;

    renderFacets();
    renderRanges();
    renderControls();
    renderCross(n);
    look.refresh();
    saveUrl();
  }

  // ---- Saved items ----------------------------------------------------------

  /** The count, and in the saved view the items no longer listed. Returns how many of those. */
  function renderSaved(): number {
    $('#saved-n').textContent = String(saved.size);
    $('#saved-open').setAttribute('aria-pressed', String(savedView));
    const gone = savedView && options ? saved.entries().filter(([id]) => !byId.has(id)) : [];
    $('#gone').hidden = !gone.length;
    // Stored text is untrusted, so it goes through esc() like the feed.
    $('#gone-list').innerHTML = gone
      .map(
        ([id, item]) =>
          `<li><span>${L.esc(item.name)}<small>Saved at ${L.money(item.price)} on ${L.esc(L.day(item.on))}</small></span>` +
          `<button type="button" class="btn" data-forget="${L.esc(id)}" data-testid="forget">Remove<span class="sr-only"> ${L.esc(item.name)}</span></button></li>`
      )
      .join('');
    return gone.length;
  }

  let quiet = 0;
  function toast(message: string) {
    if (look.isOpen()) return look.say(message);
    const box = $('#toast');
    box.textContent = message;
    clearTimeout(quiet);
    quiet = window.setTimeout(() => (box.textContent = ''), 4000);
  }

  function toggleSave(id: string) {
    const item = byId.get(id);
    const old = saved.entries().find(([key]) => key === id)?.[1];
    const name = item?.name ?? old?.name;
    if (name === undefined) return;
    const at = Array.from(grid.querySelectorAll<HTMLElement>('[data-save]')).findIndex((b) => b.dataset.save === id);
    const result = saved.toggle(id, { name, price: item?.price ?? old!.price, on: new Date().toISOString() });
    $$('[data-save]').forEach(markSaved);
    toast(
      result.full
        ? FULL_MESSAGE
        : !result.kept
        ? 'This browser blocked saving. It will last only until you leave the page.'
        : result.saved
          ? 'Saved in this browser'
          : 'Removed from saved'
    );
    if (!savedView) {
      renderSaved();
      return look.refresh();
    }
    render(true);
    // The removed card took the keyboard with it.
    if (!look.isOpen() && (document.activeElement === document.body || !document.activeElement)) {
      const left = Array.from(grid.querySelectorAll<HTMLElement>('[data-save]'));
      (left[Math.min(Math.max(at, 0), left.length - 1)] ?? $('#saved-open')).focus();
    }
  }

  // ---- Quick look -----------------------------------------------------------

  let version = '';
  const look = quickLook({
    base,
    version: () => version,
    store: (slug) => L.own(options.stores, slug),
    find: (id) => byId.get(id),
    results,
    reveal(index) {
      if (index < shown) return;
      shown = Math.ceil((index + 1) / L.PAGE) * L.PAGE;
      render(true);
    },
    opener: (id) => Array.from(grid.querySelectorAll<HTMLElement>('a[data-open]')).find((a) => a.dataset.open === id) ?? null,
    isSaved: saved.has,
    toggleSave,
    persist() {
      clearTimeout(pending);
      writeUrl();
    },
    mark() {
      for (const li of Array.from(grid.children)) li.classList.toggle('sel', (li as HTMLElement).dataset.id === look.id());
    },
    unknown() {
      $('#gone-link').hidden = false;
    },
  });

  // ---- Sidebar ------------------------------------------------------------

  function facet(id: string, key: 'cats' | 'stores' | 'brands', name: string, label: (v: string) => string, note?: (v: string) => string) {
    const box = $(id);
    const counts = L.facetCounts(pool(), filters(), key);
    const chosen = state.f[key];
    let values = Array.from(new Set([...counts.keys(), ...chosen]));
    values.sort((a, b) => (counts.get(b) ?? 0) - (counts.get(a) ?? 0) || label(a).localeCompare(label(b)));
    if (key === 'brands') {
      const words = L.queryWords(brandq.value);
      values = values.filter((v) => L.matchesWords(L.indexWords(v), words));
      // Long enough to browse; the search box reaches the rest.
      values = values.filter((v, i) => i < 60 || chosen.includes(v));
    }

    const focused = document.activeElement instanceof HTMLInputElement && box.contains(document.activeElement)
      ? document.activeElement.value
      : null;
    const top = box.scrollTop;
    box.innerHTML = values.length
      ? values
          .map((v) => {
            const count = counts.get(v) ?? 0;
            return (
              `<label class="opt${count ? '' : ' zero'}"><input type="checkbox" name="${name}" value="${L.esc(v)}"` +
              `${chosen.includes(v) ? ' checked' : ''}><span class="t">${L.esc(label(v))}${note?.(v) ?? ''}</span>` +
              `<span class="n">${count}</span></label>`
            );
          })
          .join('')
      : '<p class="none">Nothing matches the other filters.</p>';
    box.scrollTop = top;
    if (focused !== null) Array.from(box.querySelectorAll('input')).find((i) => i.value === focused)?.focus();
  }

  function renderFacets() {
    facet('#f-cat', 'cats', 'cat', (v) => L.own(L.CATEGORY_NAMES, v) ?? v);
    facet('#f-store', 'stores', 'store', (v) => L.own(storeNames, v) ?? v, (v) =>
      L.own(options.stores, v)?.stale ? '<small>Last check failed</small>' : ''
    );
    facet('#f-brand', 'brands', 'brand', (v) => v);

    const wanted = L.queryWords(state.f.q);
    const count = (key: 'drop' | 'flat', code: string) =>
      String(pool().filter((e) => e.item.ev[0] === code && L.matches(e, filters(), wanted, key)).length);
    $('#n-drop').textContent = count('drop', 'd');
    $('#n-flat').textContent = count('flat', 'l');
  }

  function histogram(selector: string, bins: number[], on: (i: number) => boolean) {
    const max = Math.max(1, ...bins);
    const width = 100 / bins.length;
    $(selector).innerHTML = bins
      .map((count, i) => {
        const height = count ? Math.max(6, Math.sqrt(count / max) * 100) : 2;
        return `<rect class="${on(i) ? 'on' : ''}" x="${(i * width + 0.4).toFixed(2)}%" y="${(100 - height).toFixed(1)}%" width="${(width - 0.8).toFixed(2)}%" height="${height.toFixed(1)}%"/>`;
      })
      .join('');
  }

  const track = (selector: string, from: number, to: number) =>
    ($(selector).innerHTML = `<rect class="rail" width="100%" height="100%" rx="2"/><rect class="span" x="${from.toFixed(1)}%" width="${Math.max(0, to - from).toFixed(1)}%" height="100%"/>`);

  /** Slider positions for the price filter. */
  function priceIndexes(): [number, number] {
    const { from, max } = state.f;
    let lo = 0;
    while (lo < lastStep && L.PRICE_STEPS[lo + 1] * 100 <= from) lo++;
    let hi = lastStep;
    if (max !== Infinity) {
      hi = 0;
      while (hi < lastStep - 1 && L.PRICE_STEPS[hi] * 100 < max) hi++;
    }
    return [lo, hi];
  }

  function range(input: HTMLInputElement, min: number, max: number, value: number, text: string) {
    input.min = String(min);
    input.max = String(max);
    input.value = String(value);
    input.setAttribute('aria-valuetext', text);
  }

  function renderRanges() {
    const { f } = state;
    const hi = f.maxoff === Infinity ? offMax : f.maxoff;
    const size = L.discountBinSize(tier);
    histogram('#off-hist', L.discountHistogram(pool(), f, tier), (i) => offMin + i * size + size - 1 >= f.min && offMin + i * size <= f.maxoff);
    range(offLo, offMin, offMax, f.min, `at least ${f.min}% off`);
    range(offHi, offMin, offMax, hi, f.maxoff === Infinity ? 'no upper limit' : `at most ${hi}% off`);
    track('#off-track', ((f.min - offMin) / (offMax - offMin)) * 100, ((hi - offMin) / (offMax - offMin)) * 100);
    $('#off-out').textContent = L.discountPhrase(f.min, f.maxoff, tier);
    // With both thumbs at the top end, the lower one has to be the one on top.
    offLo.classList.toggle('front', f.min > (offMin + offMax) / 2);

    const [lo, top] = priceIndexes();
    histogram('#price-hist', L.priceHistogram(pool(), filters()), (i) => i >= lo && i < top);
    range(priceLo, 0, lastStep, lo, f.from ? `from $${L.PRICE_STEPS[lo]}` : 'no lower limit');
    range(priceHi, 0, lastStep, top, f.max === Infinity ? 'no upper limit' : `under $${L.PRICE_STEPS[top]}`);
    track('#price-track', (lo / lastStep) * 100, (top / lastStep) * 100);
    const phrase = L.pricePhrase(f.from, f.max);
    $('#price-out').textContent = phrase.charAt(0).toUpperCase() + phrase.slice(1);
    priceLo.classList.toggle('front', lo > lastStep / 2);
    $$('[data-max]').forEach((b) => b.setAttribute('aria-pressed', String(!f.from && f.max === Number(b.dataset.max) * 100)));
  }

  // ---- The rest of the controls ---------------------------------------------

  function renderControls() {
    const { f, sort, view } = state;
    const active = L.chips(filters(), tier, storeNames).filter((c) => !savedView || c.key !== 'sold');
    const filtering = active.filter((c) => c.key !== 'q').length;
    $('#badge').hidden = !filtering;
    $('#badge').textContent = String(filtering);

    $('#chips').hidden = !active.length;
    const button = (chip: L.Chip, index: number) => {
      const el = document.createElement('button');
      el.type = 'button';
      el.className = 'chip';
      el.dataset.testid = `chip-${chip.key}`;
      el.setAttribute('aria-label', `Remove filter: ${chip.label}`);
      const text = document.createElement('span');
      text.textContent = chip.label;
      const cross = document.createElement('span');
      cross.setAttribute('aria-hidden', 'true');
      cross.textContent = '\u00d7';
      el.append(text, cross);
      el.addEventListener('click', () => {
        state.f = L.without(state.f, chip, tier);
        syncInputs();
        render();
        // Keep the keyboard where it was: the chip that moved up, else the search box.
        const left = $$('#chip-list button');
        (left[Math.min(index, left.length - 1)] ?? q).focus();
      });
      const item = document.createElement('li');
      item.append(el);
      return item;
    };
    $('#chip-list').replaceChildren(...active.map(button));

    $$('[data-cat]').forEach((b) => {
      const value = b.dataset.cat!;
      b.setAttribute('aria-pressed', String(value === 'all' ? !f.cats.length : f.cats.includes(value)));
    });
    sorts.forEach((s) => (s.value = sort));
    $$('[data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === view)));
    $('#view-toggle').textContent = view === 'grid' ? 'List' : 'Grid';
    $('#view-toggle').setAttribute('aria-label', view === 'grid' ? 'List layout' : 'Grid layout');
  }

  function renderCross(n: number) {
    // Discount limits belong to one list, so they are left out of the other.
    const there: L.Filters = { ...state.f, min: 0, maxoff: Infinity };
    const wanted = L.queryWords(there.q);
    const count = other.filter((e) => L.matches(e, there, wanted)).length;
    $('#cross').hidden = savedView || !count || !(wanted.length || state.f.cats.length || !n);
    $('#cross-link').textContent = `${n ? 'Also ' : 'See '}${count} ${count === 1 ? 'match' : 'matches'}${tier === 'mid' ? ' at 50% off or more' : ' at 30 to 49% off'}`;

    const suffix = L.writeParams(state, tier, false).toString();
    $$<HTMLAnchorElement>('[data-tier-link], #cross-link').forEach((a) => (a.href = a.pathname + (suffix ? `?${suffix}` : '')));
  }

  let pending = 0;
  function writeUrl() {
    const search = L.writeParams(state, tier);
    if (savedView) search.set('saved', '1');
    const params = search.toString();
    history.replaceState({ ...history.state, shown, y: scrollY }, '', `${location.pathname}${params ? `?${params}` : ''}${location.hash}`);
  }
  // Browsers limit how often the address may change, and a slider fires fast.
  function saveUrl() {
    clearTimeout(pending);
    pending = window.setTimeout(writeUrl, 150);
  }

  /** Puts the inputs that are not rebuilt on each render back in step. */
  function syncInputs() {
    q.value = state.f.q;
    for (const name of ['drop', 'flat', 'verified', 'sold'] as const) {
      const input = form.querySelector<HTMLInputElement>(`input[name="${name}"]`);
      if (input) input.checked = state.f[name];
    }
  }

  function change(patch: Partial<L.Filters>) {
    state.f = { ...state.f, ...patch };
    render();
  }

  function reset() {
    state.f = L.defaults(tier);
    brandq.value = '';
    syncInputs();
    render();
  }

  function clearAll() {
    if (savedView && !pool().length) savedView = false;
    reset();
    q.focus();
  }

  // ---- Events ---------------------------------------------------------------

  form.addEventListener('submit', (e) => e.preventDefault());
  form.addEventListener('change', (e) => {
    const input = e.target as HTMLInputElement;
    if (input.type !== 'checkbox') return;
    const key = { cat: 'cats', store: 'stores', brand: 'brands' }[input.name] as 'cats' | 'stores' | 'brands' | undefined;
    if (!key) return change({ [input.name]: input.checked });
    const rest = state.f[key].filter((v) => v !== input.value);
    change({ [key]: input.checked ? [...rest, input.value] : rest });
  });
  form.addEventListener('input', (e) => {
    const input = e.target as HTMLInputElement;
    if (input === brandq) return facet('#f-brand', 'brands', 'brand', (v) => v);
    if (input === offLo) {
      const min = Math.min(Number(input.value), state.f.maxoff === Infinity ? offMax : state.f.maxoff);
      change({ min });
    } else if (input === offHi) {
      const value = Math.max(Number(input.value), state.f.min);
      change({ maxoff: tier === 'top' && value >= offMax ? Infinity : value >= 49 && tier === 'mid' ? Infinity : value });
    } else if (input === priceLo) {
      const i = Math.min(Number(input.value), priceIndexes()[1] - 1);
      change({ from: L.PRICE_STEPS[i] * 100 });
    } else if (input === priceHi) {
      const i = Math.max(Number(input.value), priceIndexes()[0] + 1);
      change({ max: i === lastStep ? Infinity : L.PRICE_STEPS[i] * 100 });
    }
  });
  $$('[data-max]').forEach((b) =>
    b.addEventListener('click', () => {
      const max = Number(b.dataset.max) * 100;
      change({ from: 0, max: !state.f.from && state.f.max === max ? Infinity : max });
    })
  );
  $$('[data-cat]').forEach((b) =>
    b.addEventListener('click', () => {
      const value = b.dataset.cat!;
      const only = state.f.cats.length === 1 && state.f.cats[0] === value;
      change({ cats: value === 'all' || only ? [] : [value] });
    })
  );
  $$('[data-view]').forEach((b) =>
    b.addEventListener('click', () => {
      state.view = b.dataset.view as L.View;
      render(true);
    })
  );
  $('#view-toggle').addEventListener('click', () => {
    state.view = state.view === 'grid' ? 'list' : 'grid';
    render(true);
  });
  $('#saved-open').addEventListener('click', () => {
    savedView = !savedView;
    render();
    scrollTo({ top: 0 });
  });
  // One listener for every card, cached or not.
  grid.addEventListener('click', (e) => {
    const el = (e.target as Element).closest<HTMLElement>('[data-save], a[data-open]');
    // On the plain page the links work by themselves.
    if (!el || broken) return;
    if (el.dataset.save !== undefined) return toggleSave(el.dataset.save);
    // Modified clicks keep the link's own meaning.
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    const item = byId.get(el.dataset.open!);
    if (!item) return;
    $('#gone-link').hidden = true;
    // Only after it opened: if the panel fails, the link still goes somewhere.
    look.open(item);
    e.preventDefault();
  });
  $('#gone-list').addEventListener('click', (e) => {
    const button = (e.target as Element).closest<HTMLElement>('[data-forget]');
    if (!button) return;
    toggleSave(button.dataset.forget!);
    ($('#gone-list button') ?? $('#saved-open')).focus();
  });
  $('#gone-link-close').addEventListener('click', () => {
    $('#gone-link').hidden = true;
    q.focus();
  });
  // Saved or removed in another tab.
  addEventListener('storage', () => {
    saved.load();
    $$('[data-save]').forEach(markSaved);
    if (savedView && options) render(true);
    else renderSaved();
  });
  sorts.forEach((s) =>
    s.addEventListener('change', () => {
      if (L.isSort(s.value)) state.sort = s.value;
      render();
    })
  );
  q.addEventListener('input', () => change({ q: q.value.trim() }));
  $('#more').addEventListener('click', () => {
    const first = shown;
    shown += L.PAGE;
    render(true);
    grid.children[first]?.querySelector<HTMLElement>('a')?.focus();
  });
  $('#reset').addEventListener('click', reset);
  $('#sheet-reset').addEventListener('click', reset);
  $('#clear').addEventListener('click', clearAll);
  $('#clear-all').addEventListener('click', clearAll);

  const opener = $('#filters-open');
  opener.addEventListener('click', () => {
    $('#sheet-body').append(form);
    sheet.showModal();
  });
  $('#sheet-close').addEventListener('click', () => sheet.close());
  $('#apply').addEventListener('click', () => sheet.close());
  sheet.addEventListener('close', () => {
    side.append(form);
    opener.focus();
  });
  // Keep Tab inside the sheet.
  sheet.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab') return;
    const stops = Array.from(sheet.querySelectorAll<HTMLElement>('button, input, select, summary, a[href]')).filter(
      (el) => el.offsetParent !== null
    );
    const edge = e.shiftKey ? stops[0] : stops.at(-1);
    if (document.activeElement !== edge) return;
    e.preventDefault();
    (e.shiftKey ? stops.at(-1) : stops[0])?.focus();
  });
  matchMedia('(min-width: 900px)').addEventListener('change', (e) => {
    if (e.matches && sheet.open) sheet.close();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || sheet.open || document.querySelector('#look:modal')) return;
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
    e.preventDefault();
    q.focus();
  });
  addEventListener('pagehide', writeUrl);

  // ---- Load -----------------------------------------------------------------

  async function load() {
    $('#load-error').hidden = true;
    document.documentElement.classList.add('js');
    try {
      const res = await fetch(app.dataset.src!);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = L.readList(await res.json());
      const stores = Object.fromEntries(data.stores.map((s) => [s.slug, s]));
      storeNames = Object.fromEntries(data.stores.map((s) => [s.slug, s.name]));
      options = { base, stores };
      updated = L.day(data.generated_at);
      const text = (item: L.Item) => L.searchText(item, stores);
      list = L.entries(data.items.filter((i) => i.tier === tier), text);
      other = L.entries(data.items.filter((i) => i.tier !== tier), text);
      version = data.generated_at;
      // This page's list wins when an id is on both.
      for (const { item } of [...other, ...list]) byId.set(item.id, item);
      state.f = L.knownFilters(state.f, {
        cats: new Set([...Object.keys(L.CATEGORY_NAMES), ...data.items.map((i) => i.cat)]),
        stores: new Set(data.stores.map((s) => s.slug)),
        brands: new Set(data.items.flatMap((i) => i.brand ?? [])),
      });
    } catch (err) {
      console.error('List data failed to load:', err);
      // Back to the plain page: every deal listed, no controls that cannot work.
      document.documentElement.classList.remove('js');
      $('#load-error').hidden = false;
      return;
    }
    broken = false;
    built.clear();
    try {
      syncInputs();
    } catch (err) {
      return plainPage(err);
    }
    render(true);
    if (broken) return;
    document.documentElement.classList.add('ready');

    const arrival = (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined)?.type;
    if (arrival === 'back_forward' && history.state?.y) scrollTo(0, history.state.y);
    // Hiding cards moves the page under a #stores link, so go there again.
    else if (location.hash === '#stores' && arrival === 'navigate') $('#stores').scrollIntoView();
    try {
      look.follow();
    } catch (err) {
      plainPage(err);
    }
  }

  $('#retry').addEventListener('click', async () => {
    await load();
    // The button hid while loading and took the keyboard with it.
    if (!$('#load-error').hidden) return $('#retry').focus();
    if (look.isOpen()) return;
    (grid.querySelector<HTMLElement>('a[data-open]') ?? $<HTMLElement>('#clear')).focus();
  });
  void load();
}

const app = document.getElementById('app');
if (app) start(app);
