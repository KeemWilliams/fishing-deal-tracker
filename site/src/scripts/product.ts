// Save and Share on a product page.
import { FULL_MESSAGE, savedStore } from './saved';
import { shareLink } from './share';

const tools = document.getElementById('tools');
if (tools) {
  const { id = '', name = '', price = '0' } = tools.dataset;
  const saved = savedStore();
  const save = document.getElementById('product-save')!;
  const share = document.getElementById('product-share')!;
  const status = document.getElementById('tool-status')!;

  const render = () => {
    const on = saved.has(id);
    save.setAttribute('aria-pressed', String(on));
    save.textContent = on ? 'Saved' : 'Save';
    // The label stays "Save" for screen readers; the pressed state says the rest.
    save.setAttribute('aria-label', `Save ${name}`);
    document.getElementById('saved-n')!.textContent = String(saved.size);
    document.getElementById('saved-link')!.hidden = saved.size === 0;
  };

  save.addEventListener('click', () => {
    const result = saved.toggle(id, { name, price: Number(price), on: new Date().toISOString() });
    render();
    status.textContent = result.full
      ? FULL_MESSAGE
      : !result.kept
      ? 'This browser blocked saving. It will last only until you leave the page.'
      : result.saved
        ? 'Saved in this browser'
        : 'Removed from saved';
  });
  share.addEventListener('click', async () => {
    const url = location.origin + location.pathname;
    const result = await shareLink(url, name);
    status.textContent = result === 'copied' ? 'Link copied' : result === 'failed' ? 'Could not copy. Copy the address from the address bar.' : '';
  });
  addEventListener('storage', () => {
    saved.load();
    render();
  });

  render();
  tools.hidden = false;
}
