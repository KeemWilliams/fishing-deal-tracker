// The checks that stop a bad build: the CSP on every page and matching product slugs.
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { checkCsp, cspProblem } from '../../scripts/check-csp.mjs';
import { loadProductPages } from './feed';
import { loadHistoryFiles } from './history-data';

const meta = `<meta http-equiv="Content-Security-Policy" content="default-src &#39;self&#39;; script-src &#39;self&#39;">`;
let dir = '';
const previousDir = process.env.FEED_LOCAL_DIR;

beforeAll(async () => {
  dir = await mkdtemp(join(tmpdir(), 'fpt-guards-'));
});
afterAll(async () => {
  if (previousDir === undefined) delete process.env.FEED_LOCAL_DIR;
  else process.env.FEED_LOCAL_DIR = previousDir;
  await rm(dir, { recursive: true, force: true });
});

describe('the CSP build check', () => {
  it('passes a page with the policy first', () => {
    expect(cspProblem(`<head>${meta}<script src="a.js"></script></head>`)).toBeNull();
  });

  it('fails a missing, late or loose policy', () => {
    expect(cspProblem('<head></head>')).toBe('no Content-Security-Policy');
    expect(cspProblem(`<script></script>${meta}`)).toBe('a script comes before the policy');
    expect(cspProblem(meta.replace('script-src &#39;self&#39;', 'script-src &#39;self&#39; &#39;unsafe-inline&#39;'))).toContain('unsafe');
  });

  it('looks at every page in every folder', async () => {
    const out = join(dir, 'dist');
    await mkdir(join(out, 'p', 'x'), { recursive: true });
    await writeFile(join(out, 'index.html'), meta);
    await writeFile(join(out, 'p', 'x', 'index.html'), '<head></head>');
    const result = await checkCsp(out);
    expect(result.pages).toBe(2);
    expect(result.failed).toHaveLength(1);
  });
});

describe('product files', () => {
  it('stops the build when a file names another slug', async () => {
    const latest = join(dir, 'feed', 'latest');
    await mkdir(join(latest, 'products'), { recursive: true });
    await writeFile(join(latest, 'deals.json'), JSON.stringify({ deals: [{ product_slug: 'alpha', discount_pct: 60 }] }));
    const product = { slug: '../../other', name: 'x', brand: 'x', category: 'reel', variants: [] };
    await writeFile(join(latest, 'products', 'alpha.json'), JSON.stringify(product));
    process.env.FEED_LOCAL_DIR = join(dir, 'feed');
    const message = 'products/alpha.json has slug "../../other"';
    await expect(loadProductPages()).rejects.toThrow(message);
    await expect(loadHistoryFiles()).rejects.toThrow(message);
  });
});
