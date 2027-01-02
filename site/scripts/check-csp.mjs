// A production build must carry the Content-Security-Policy in every page:
// GitHub Pages sends no headers of ours. A development-mode build leaves it out,
// so this fails the build rather than let such a dist/ be published.
import { readdir, readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

/** What is wrong with one page, or null. The policy has to come before any script it governs. */
export function cspProblem(html) {
  const meta = /<meta http-equiv="Content-Security-Policy" content="([^"]*)"/.exec(html);
  if (!meta) return 'no Content-Security-Policy';
  const policy = meta[1].replaceAll('&#39;', "'");
  if (!policy.includes("default-src 'self'") || !policy.includes("script-src 'self'")) return 'the policy is not the site policy';
  if (policy.includes("'unsafe-")) return 'the policy allows unsafe sources';
  const script = html.search(/<script[\s>]/);
  return script !== -1 && script < meta.index ? 'a script comes before the policy' : null;
}

/** Every failing page under `dir`, and how many pages were looked at. */
export async function checkCsp(dir) {
  const pages = (await readdir(dir, { recursive: true })).filter((name) => name.endsWith('.html'));
  const failed = [];
  for (const page of pages) {
    const problem = cspProblem(await readFile(join(dir, page), 'utf8'));
    if (problem) failed.push(`${page}: ${problem}`);
  }
  return { pages: pages.length, failed };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { pages, failed } = await checkCsp(resolve(process.argv[2] ?? 'dist'));
  if (!pages || failed.length) {
    console.error(`CSP check failed: ${failed.length} of ${pages} pages.\n${failed.slice(0, 10).join('\n')}`);
    process.exit(1);
  }
  console.log(`CSP check passed: ${pages} pages.`);
}
