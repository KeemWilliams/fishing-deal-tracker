// Search, category, filters, sort and paging over the cards rendered at build
// time. Without this file every card is listed and the controls stay hidden.
(function () {
  const layout = document.getElementById('layout');
  const grid = document.getElementById('grid');
  if (!layout || !grid) return;

  const PAGE = 48;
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
    text: el.dataset.search,
    verified: el.dataset.verified === '1',
    sold: el.dataset.sold === '1',
  }));

  let cat = 'all';
  let shown = PAGE;

  function read() {
    const data = new FormData(form);
    return {
      words: q.value.trim().toLowerCase().split(/\s+/).filter(Boolean),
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
    f.words.every((w) => c.text.includes(w));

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
    const found = cards.filter((c) => matches(c, f)).sort((a, b) => Number(a.sold) - Number(b.sold) || sorters[sort.value](a, b));
    const visible = new Set(found.slice(0, shown));
    cards.forEach((c) => (c.el.hidden = !visible.has(c)));
    found.forEach((c) => grid.appendChild(c.el));

    const n = found.length;
    $('count').textContent = `${n} ${n === 1 ? 'product' : 'products'}${tier === 'mid' ? ' at 30 to 49% off' : ' at 50% off or more'}`;
    $('no-match').hidden = n > 0;
    $('more-row').hidden = n <= shown;
    $('more').textContent = `Show ${Math.min(PAGE, n - shown)} more`;
    $('apply').textContent = `Show ${n} ${n === 1 ? 'product' : 'products'}`;

    const active =
      (f.min > minDefault) + (f.max !== Infinity) + f.verified + f.sold + f.stores.length;
    $('filters-open').textContent = active ? `Filters (${active})` : 'Filters';

    const params = query(f);
    const suffix = params.toString() ? `?${params}` : '';
    const url = new URLSearchParams(params);
    if (f.min > minDefault) url.set('min', String(f.min));
    history.replaceState(null, '', `${location.pathname}${url.toString() ? `?${url}` : ''}${location.hash}`);
    tierLinks.forEach((a) => (a.href = a.pathname + suffix));

    const elsewhere = other.filter(([c, stores, pct, price, text, verified, sold]) =>
      matches({ cat: c, stores, pct, price, text, verified: !!verified, sold: !!sold }, { ...f, min: 0 })
    ).length;
    $('cross').hidden = !elsewhere || !(f.words.length || cat !== 'all' || !n);
    const link = $('cross-link');
    link.href = link.pathname + suffix;
    link.textContent = `${n ? 'Also ' : 'See '}${elsewhere} ${elsewhere === 1 ? 'match' : 'matches'}${tier === 'mid' ? ' at 50% off or more' : ' at 30 to 49% off'}`;
  }

  function changed() {
    shown = PAGE;
    render();
  }

  function setCategory(value) {
    cat = catButtons.some((b) => b.dataset.cat === value) ? value : 'all';
    catButtons.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.cat === cat)));
  }

  function findStore() {
    const value = storeq.value.trim().toLowerCase();
    form.querySelectorAll('.store').forEach((l) => (l.hidden = !l.textContent.toLowerCase().includes(value)));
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
  $('clear').addEventListener('click', () => {
    q.value = '';
    setCategory('all');
    resetFilters();
    q.focus();
  });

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
  render();
})();
