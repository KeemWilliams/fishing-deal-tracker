// Search, category, filters, sort and paging over the cards rendered at build
// time. Without this file every card is listed and the controls stay hidden.
(function () {
  const layout = document.getElementById('layout');
  const grid = document.getElementById('grid');
  if (!layout || !grid) return;

  const PAGE = 48;
  const L = globalThis.ListLogic;
  const $ = (id) => document.getElementById(id);
  const form = $('filters');
  const q = $('q');
  const sort = $('sort');
  const sheet = $('sheet');
  const side = $('side');
  const storeq = $('storeq');
  const catButtons = Array.from(document.querySelectorAll('[data-cat]'));
  const tierLinks = Array.from(document.querySelectorAll('[data-tier-link]'));
  const tier = layout.dataset.tier;
  const minDefault = tier === 'mid' ? 30 : 50;
  const other = JSON.parse(layout.dataset.other || '[]');

  const cards = Array.from(grid.querySelectorAll('[data-card]')).map((el, index) => ({
    el,
    index,
    cat: el.dataset.category,
    stores: el.dataset.stores.split(' '),
    pct: Number(el.dataset.pct),
    price: Number(el.dataset.price),
    save: Number(el.dataset.save),
    firstSeen: el.dataset.new,
    words: L.indexWords(el.dataset.search),
    verified: el.dataset.verified === '1',
    sold: el.dataset.sold === '1',
  }));

  const storeNames = Object.fromEntries(
    Array.from(form.querySelectorAll('input[name="store"]'), (i) => [i.value, i.nextElementSibling.textContent])
  );
  const elsewhereIndex = other.map(([c, stores, pct, price, text, verified, sold]) => ({
    cat: c,
    stores,
    pct,
    price,
    words: L.indexWords(text),
    verified: !!verified,
    sold: !!sold,
  }));

  let cat = 'all';
  // Kept in the history entry, so coming Back shows as many cards as before.
  let shown = history.state?.shown || PAGE;

  function read() {
    const data = new FormData(form);
    return {
      q: q.value.trim(),
      words: L.queryWords(q.value),
      cat,
      min: Number(data.get('min')) || minDefault,
      max: data.get('max') ? Number(data.get('max')) * 100 : Infinity,
      verified: data.has('verified'),
      sold: data.has('sold'),
      stores: data.getAll('store'),
    };
  }

  const matches = (c, f) =>
    (f.cat === 'all' || c.cat === f.cat) &&
    c.pct >= f.min &&
    c.price < f.max &&
    (!f.verified || c.verified) &&
    (f.sold || !c.sold) &&
    (!f.stores.length || c.stores.some((s) => f.stores.includes(s))) &&
    L.matchesWords(c.words, f.words);

  const sorters = {
    best: (a, b) => a.index - b.index,
    pct: (a, b) => b.pct - a.pct,
    save: (a, b) => b.save - a.save,
    price: (a, b) => a.price - b.price,
    new: (a, b) => b.firstSeen.localeCompare(a.firstSeen),
  };

  // Section, search and filters live in the URL so Back and the tabs keep them.
  function query(f) {
    const p = new URLSearchParams();
    if (q.value.trim()) p.set('q', q.value.trim());
    if (cat !== 'all') p.set('cat', cat);
    f.stores.forEach((s) => p.append('store', s));
    if (f.max !== Infinity) p.set('max', String(f.max / 100));
    if (f.verified) p.set('verified', '1');
    if (f.sold) p.set('sold', '1');
    if (sort.value !== 'best') p.set('sort', sort.value);
    return p;
  }

  function render() {
    const f = read();
    // A search that names a category lists that category first under "Best first".
    const wanted = sort.value === 'best' ? L.intentCategories(f.words) : [];
    const found = cards
      .filter((c) => matches(c, f))
      .sort(
        (a, b) =>
          Number(a.sold) - Number(b.sold) ||
          Number(wanted.includes(b.cat)) - Number(wanted.includes(a.cat)) ||
          sorters[sort.value](a, b)
      );
    const visible = new Set(found.slice(0, shown));
    cards.forEach((c) => (c.el.hidden = !visible.has(c)));
    found.forEach((c) => grid.appendChild(c.el));

    const n = found.length;
    $('count').textContent = L.countLine(n, f, tier, storeNames);
    $('no-match').hidden = n > 0;
    $('no-match-advice').textContent = L.emptyAdvice(f, tier);
    $('more-row').hidden = n <= shown;
    $('more').textContent = `Show ${Math.min(PAGE, n - shown)} more`;
    $('apply').textContent = `Show ${n} ${n === 1 ? 'product' : 'products'}`;

    const active = (f.min > minDefault) + (f.max !== Infinity) + f.verified + f.sold + f.stores.length;
    $('filters-open').textContent = active ? `Filters (${active})` : 'Filters';
    renderChips(L.chips(f, tier, storeNames));

    const params = query(f);
    const suffix = params.toString() ? `?${params}` : '';
    const url = new URLSearchParams(params);
    if (f.min > minDefault) url.set('min', String(f.min));
    history.replaceState({ shown }, '', `${location.pathname}${url.toString() ? `?${url}` : ''}${location.hash}`);
    tierLinks.forEach((a) => (a.href = a.pathname + suffix));

    const elsewhere = elsewhereIndex.filter((c) => matches(c, { ...f, min: 0 })).length;
    $('cross').hidden = !elsewhere || !(f.words.length || cat !== 'all' || !n);
    const link = $('cross-link');
    link.href = link.pathname + suffix;
    link.textContent = `${n ? 'Also ' : 'See '}${elsewhere} ${elsewhere === 1 ? 'match' : 'matches'}${tier === 'mid' ? ' at 50% off or more' : ' at 30 to 49% off'}`;
  }

  function renderChips(list) {
    $('chips').hidden = list.length === 0;
    $('chip-list').replaceChildren(
      ...list.map((chip, index) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'chip';
        button.dataset.testid = `chip-${chip.key}`;
        button.setAttribute('aria-label', `Remove filter: ${chip.label}`);
        const text = document.createElement('span');
        text.textContent = chip.label;
        const cross = document.createElement('span');
        cross.setAttribute('aria-hidden', 'true');
        cross.textContent = '\u00d7';
        button.append(text, cross);
        button.addEventListener('click', () => removeFilter(chip, index));
        const item = document.createElement('li');
        item.append(button);
        return item;
      })
    );
  }

  function removeFilter(chip, index) {
    const check = (name, value) => {
      const input = form.querySelector(`input[name="${name}"][value="${CSS.escape(value)}"]`);
      if (input) input.checked = true;
    };
    if (chip.key === 'q') q.value = '';
    else if (chip.key === 'cat') setCategory('all');
    else if (chip.key === 'min') check('min', String(minDefault));
    else if (chip.key === 'max') check('max', '');
    else {
      const value = chip.key === 'store' ? chip.value : '1';
      const input = form.querySelector(`input[name="${chip.key}"][value="${CSS.escape(value)}"]`);
      if (input) input.checked = false;
    }
    findStore();
    changed();
    // Keep the keyboard where it was: the chip that moved up, else the search box.
    const left = $('chip-list').querySelectorAll('button');
    (left[Math.min(index, left.length - 1)] || q).focus();
  }

  function changed() {
    shown = PAGE;
    render();
  }

  function setCategory(value) {
    cat = catButtons.some((b) => b.dataset.cat === value) ? value : 'all';
    catButtons.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.cat === cat)));
  }

  // A store with nothing on this list shows only while it is ticked (from a link).
  function findStore() {
    const words = L.queryWords(storeq.value);
    form.querySelectorAll('.store').forEach((label) => {
      const input = label.querySelector('input');
      const empty = label.hasAttribute('data-none') && !input.checked;
      label.hidden = empty || !L.matchesWords(L.indexWords(input.nextElementSibling.textContent), words);
    });
  }

  function restore() {
    const p = new URLSearchParams(location.search);
    q.value = p.get('q') || '';
    setCategory(p.get('cat') || 'all');
    const stores = p.getAll('store');
    form.querySelectorAll('input').forEach((input) => {
      if (input.name === 'store') input.checked = stores.includes(input.value);
      else if (input.name === 'min' || input.name === 'max') {
        if (p.get(input.name) === input.value) input.checked = true;
      } else if (input.type === 'checkbox') input.checked = p.has(input.name);
    });
    if (Object.hasOwn(sorters, p.get('sort') || '')) sort.value = p.get('sort');
  }

  function clearAll() {
    q.value = '';
    setCategory('all');
    resetFilters();
    q.focus();
  }

  function resetFilters() {
    form.reset();
    storeq.value = '';
    findStore();
    changed();
  }

  catButtons.forEach((b) =>
    b.addEventListener('click', () => {
      setCategory(b.dataset.cat);
      changed();
    })
  );
  form.addEventListener('change', changed);
  form.addEventListener('submit', (e) => e.preventDefault());
  storeq.addEventListener('input', findStore);
  q.addEventListener('input', changed);
  sort.addEventListener('change', changed);
  $('more').addEventListener('click', () => {
    const first = shown;
    shown += PAGE;
    render();
    grid.querySelectorAll('[data-card]:not([hidden])')[first]?.querySelector('a')?.focus();
  });
  $('reset').addEventListener('click', resetFilters);
  $('clear').addEventListener('click', clearAll);
  $('clear-all').addEventListener('click', clearAll);

  $('filters-open').addEventListener('click', () => {
    $('sheet-body').append(form);
    sheet.showModal();
  });
  $('sheet-close').addEventListener('click', () => sheet.close());
  $('apply').addEventListener('click', () => sheet.close());
  sheet.addEventListener('close', () => side.append(form));
  window.matchMedia('(min-width: 1000px)').addEventListener('change', (e) => {
    if (e.matches && sheet.open) sheet.close();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || sheet.open) return;
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
    e.preventDefault();
    q.focus();
  });

  document.querySelectorAll('[data-js]').forEach((el) => (el.hidden = false));
  restore();
  findStore();
  render();
  // Hiding cards moves the page under a #stores link, so go there again.
  const arrival = performance.getEntriesByType('navigation')[0]?.type;
  if (location.hash === '#stores' && arrival === 'navigate') $('stores')?.scrollIntoView();
})();
