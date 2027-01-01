// Search matching and filter wording for the list pages. Pure functions, no
// DOM, so vitest runs this same file. Loaded before list.js.
(function () {
  const plain = (text) =>
    String(text)
      .normalize('NFKD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/['\u2019\u2018`\u00b4]/g, '');

  const split = (text) => text.split(/[^a-z0-9]+/).filter(Boolean);

  // Just enough that "reels" and "reel", "flies" and "fly" meet.
  function stem(word) {
    if (word.length > 4 && word.endsWith('ies')) return `${word.slice(0, -3)}y`;
    if (/(ches|shes|sses|xes)$/.test(word)) return word.slice(0, -2);
    if (word.length > 2 && word.endsWith('s') && !word.endsWith('ss')) return word.slice(0, -1);
    return word;
  }

  /** Every form a query word may start with: each word, its stem, and hyphenated words joined up. */
  function indexWords(text) {
    const words = new Set();
    for (const chunk of plain(text).split(/\s+/)) {
      const parts = split(chunk);
      if (parts.length > 1) parts.push(parts.join(''));
      for (const part of parts) words.add(part).add(stem(part));
    }
    return Array.from(words);
  }

  const queryWords = (query) => split(plain(query)).map(stem);

  const matchesWords = (index, words) => words.every((word) => index.some((entry) => entry.startsWith(word)));

  const HEADS = {
    rod: ['rod'],
    reel: ['reel'],
    combo: ['combo'],
    hard_bait: ['bait'],
    soft_bait: ['bait'],
    line: ['line'],
    terminal: ['terminal'],
    tackle_storage: ['storage'],
    tools: ['tool'],
    net: ['net'],
    electronics: ['electronic'],
    waders: ['wader', 'boot'],
    kayak: ['kayak', 'paddle'],
    apparel: ['apparel'],
  };

  /** "spinning reel" asks for reels: the last word names the thing wanted. */
  function intentCategories(words) {
    const head = words[words.length - 1];
    return Object.keys(HEADS).filter((category) => HEADS[category].includes(head));
  }

  const NOUNS = {
    all: ['product', 'products'],
    rod: ['rod', 'rods'],
    reel: ['reel', 'reels'],
    combo: ['combo', 'combos'],
    hard_bait: ['hard bait', 'hard baits'],
    soft_bait: ['soft bait', 'soft baits'],
    line: ['line product', 'line products'],
    terminal: ['terminal tackle item', 'terminal tackle items'],
    tackle_storage: ['storage item', 'storage items'],
    tools: ['tool', 'tools'],
    net: ['net', 'nets'],
    electronics: ['electronics item', 'electronics items'],
    waders: ['waders or footwear item', 'waders and footwear items'],
    kayak: ['kayak or paddle item', 'kayak and paddle items'],
    apparel: ['apparel item', 'apparel items'],
    other: ['other item', 'other items'],
  };
  const CATEGORY_CHIPS = {
    rod: 'Rods',
    reel: 'Reels',
    combo: 'Combos',
    hard_bait: 'Hard baits',
    soft_bait: 'Soft baits',
    line: 'Line',
    terminal: 'Terminal tackle',
    tackle_storage: 'Tackle storage',
    tools: 'Tools',
    net: 'Nets',
    electronics: 'Electronics',
    waders: 'Waders & footwear',
    kayak: 'Kayaks and paddles',
    apparel: 'Apparel',
    other: 'Other gear',
  };

  const floor = (tier) => (tier === 'mid' ? 30 : 50);
  const discount = (min, tier) => (tier === 'mid' ? `${min} to 49% off` : `${min}% off or more`);
  const underPrice = (cents) => `under $${cents / 100}`;

  function countLine(n, f, tier, storeNames) {
    const noun = (NOUNS[f.cat] || NOUNS.all)[n === 1 ? 0 : 1];
    const parts = [`${n} ${noun}`, discount(f.min, tier)];
    if (f.max !== Infinity) parts.push(underPrice(f.max));
    if (f.stores.length === 1) parts.push(`at ${storeNames[f.stores[0]] || f.stores[0]}`);
    else if (f.stores.length) parts.push(`at ${f.stores.length} stores`);
    if (queryWords(f.q).length) parts.push(`matching \u201c${f.q}\u201d`);
    if (f.verified) parts.push('with checked price history');
    if (f.sold) parts.push('including sold out');
    return parts.join(', ');
  }

  /** One entry per active filter, in the order they are shown. */
  function chips(f, tier, storeNames) {
    const list = [];
    if (queryWords(f.q).length) list.push({ key: 'q', label: `Search: ${f.q}` });
    if (f.cat !== 'all') list.push({ key: 'cat', label: CATEGORY_CHIPS[f.cat] || f.cat });
    if (f.min > floor(tier)) list.push({ key: 'min', label: discount(f.min, tier) });
    if (f.max !== Infinity) list.push({ key: 'max', label: underPrice(f.max).replace('u', 'U') });
    if (f.verified) list.push({ key: 'verified', label: 'Checked price history' });
    if (f.sold) list.push({ key: 'sold', label: 'Including sold out' });
    for (const slug of f.stores) list.push({ key: 'store', value: slug, label: storeNames[slug] || slug });
    return list;
  }

  function emptyAdvice(f, tier) {
    const ideas = [
      f.cat !== 'all' && 'another category',
      f.min > floor(tier) && 'a lower discount',
      f.max !== Infinity && 'a higher price limit',
      f.stores.length > 0 && 'more stores',
      f.verified && 'turning off checked price history',
    ].filter(Boolean);
    const last = ideas.pop();
    const rest = last ? (ideas.length ? `${ideas.join(', ')} or ${last}` : last) : '';
    if (queryWords(f.q).length) {
      return `Check the spelling or use fewer words.${rest ? ` You could also try ${rest}.` : ''}`;
    }
    return rest ? `Try ${rest}.` : 'Check back after the next price check.';
  }

  globalThis.ListLogic = { indexWords, queryWords, matchesWords, intentCategories, countLine, chips, emptyAdvice };
})();
