// The site drops the buy link of any store it does not list, so the list must
// cover config/retailers.yaml (fault 2 of the clearance fix plan).
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { IMAGE_HOSTS, safeRetailerUrl } from './safe-url';

const yaml = readFileSync(new URL('../../../config/retailers.yaml', import.meta.url), 'utf8');

const stores = yaml
  .split(/^ {2}- slug: /m)
  .slice(1)
  .map((block) => ({
    slug: block.match(/^\w+/)![0],
    enabled: /^ {4}enabled: true\b/m.test(block),
    hosts: block.match(/^ {4}allowed_hosts: \[(.*)\]/m)![1].split(',').map((h) => h.trim()),
  }));

const enabled = stores.filter((store) => store.enabled);

const unlinked = () =>
  enabled
    .filter((s) => s.hosts.some((host) => safeRetailerUrl(`https://${host}/x`, s.slug) === null))
    .map((s) => s.slug)
    .sort();

describe('site host list against config/retailers.yaml', () => {
  it('reads the enabled stores from the config', () => {
    expect(enabled.length).toBeGreaterThan(10);
  });

  it('links every enabled store', () => {
    expect(unlinked()).toEqual([]);
  });

  it('allows photos from the Shopify CDN and exactly the configured store hosts', () => {
    const hosts = new Set(['cdn.shopify.com', ...stores.flatMap((s) => s.hosts)]);
    expect([...IMAGE_HOSTS].sort()).toEqual([...hosts].sort());
  });
});
