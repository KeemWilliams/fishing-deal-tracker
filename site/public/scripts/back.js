// "Back to deals" returns to the list the visitor came from, filters and place
// included. Without that, the link's own href (the right list) is used.
(function () {
  const link = document.querySelector('[data-back]');
  if (!link || !document.referrer) return;

  let from;
  try {
    from = new URL(document.referrer);
  } catch {
    return;
  }
  const base = link.dataset.base;
  if (from.origin !== location.origin || ![base, `${base}under-50/`].includes(from.pathname)) return;

  link.href = from.pathname + from.search;
  link.addEventListener('click', (event) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    // A new tab has nothing to go back to, and a #anchor on this page adds a step.
    if (history.length < 2 || location.hash) return;
    event.preventDefault();
    history.back();
  });
})();
