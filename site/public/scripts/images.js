// A photo that fails to load is removed, revealing the plate under it. The CSP
// blocks onerror attributes, so this is done from a file.
(function () {
  const drop = (img) => img.remove();
  document.addEventListener(
    'error',
    (event) => {
      const el = event.target;
      if (el instanceof HTMLImageElement && el.closest('.media')) drop(el);
    },
    true
  );
  // Images that failed before this script ran.
  document.querySelectorAll('.media img').forEach((img) => {
    if (img.complete && img.naturalWidth === 0) drop(img);
  });
})();
