import retailersYaml from '../../../config/retailers.yaml?raw';

// Outbound retailer link validation. The deals feed is an external export
// (apps/fishing-price-tracker/contracts/export.schema.json) — this site
// renders whatever it contains, so a compromised or buggy export must never
// be able to turn a "View at Retailer" button into a javascript:, data:, or
// off-site link. See knowledge/security/ review 2026-09-12 (DealCard.astro:92,
// pages/p/[slug].astro:66 rendered retailer_url/offer.url with no check).
//
// Scoped per-retailer (not a flat host allowlist) so the feed can't point one
// retailer's deal at another retailer's domain, on top of blocking non-https
// schemes entirely. Hosts mirror the BASE_URL constants in the scraper
// adapters (apps/fishing-price-tracker/fpt/adapters/*.py) — update both
// together if a retailer's domain changes.
const RETAILER_ALLOWED_HOSTS: Readonly<Record<string, readonly string[]>> = {
  tackle_warehouse: ['tacklewarehouse.com', 'www.tacklewarehouse.com'],
  academy: ['academy.com', 'www.academy.com'],
  jandh: ['jandh.com', 'www.jandh.com'],
  fishusa: ['fishusa.com', 'www.fishusa.com'],
  tackledirect: ['tackledirect.com', 'www.tackledirect.com'],
  alltackle: ['alltackle.com', 'www.alltackle.com'],
  // Added 2026-09-13 for the redesign brief. basspro/cabelas/dicks have no
  // adapter yet (see apps/fishing-price-tracker/config/retailers.yaml) --
  // these entries only make safeRetailerUrl ready for them, they don't imply
  // the scraper tracks them. fishingonline/discounttackle/rodlocker hosts
  // mirror retailers.yaml's `allowed_hosts` for those three exactly (single
  // canonical host each -- see that file's 2026-09-12 comment).
  basspro: ['basspro.com', 'www.basspro.com'],
  cabelas: ['cabelas.com', 'www.cabelas.com'],
  dicks: ['dickssportinggoods.com', 'www.dickssportinggoods.com'],
  fishingonline: ['www.fishingonline.com'],
  discounttackle: ['discounttackle.com'],
  rodlocker: ['rodlocker.com'],
  // Brand and outdoor stores, mirrored from retailers.yaml `allowed_hosts`.
  abugarcia: ['www.abugarcia.com'],
  penn: ['www.pennfishing.com'],
  pflueger: ['pfluegerfishing.com'],
  uglystik: ['www.uglystik.com'],
  berkley: ['www.berkley-fishing.com'],
  shimano: ['fishshop.shimano.com'],
  gloomis: ['fishshop.shimano.com'],
  powerpro: ['fishshop.shimano.com'],
  jackall: ['fishshop.shimano.com'],
  sportsmans_warehouse: ['www.sportsmans.com'],
  sportsmans_guide: ['www.sportsmansguide.com'],
  fishermenssource: ['fishermenssource.com'],
  thornebros: ['www.thornebros.com'],
  paddleva: ['paddleva.com'],
  mossycreek: ['mossycreekflyfishing.com'],
  mudhole: ['mudhole.com'],
};

/**
 * Returns `url` unchanged if it is a well-formed https URL whose host is on
 * the given retailer's allowlist. Returns `null` for anything else --
 * unparsable strings, non-https schemes (javascript:, data:, http:,
 * protocol-relative //host), unknown retailer slugs, or a host that doesn't
 * match that retailer. Callers must treat `null` as "no link" (render plain
 * text), never fall back to the raw input.
 */
export function safeRetailerUrl(url: string, retailerSlug: string): string | null {
  const allowedHosts = RETAILER_ALLOWED_HOSTS[retailerSlug];
  if (!allowedHosts || allowedHosts.length === 0) return null;

  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }

  if (parsed.protocol !== 'https:') return null;
  if (!allowedHosts.includes(parsed.hostname.toLowerCase())) return null;

  return url;
}

// Product photo hosts. A visitor's browser requests every image URL the feed
// holds, so an unlisted host could be used to track them: only these are
// loaded, and the CSP img-src in BaseLayout.astro is built from the same list.
// Read from config/retailers.yaml (inlined at build time): the `allowed_hosts`
// of each enabled store, plus cdn.shopify.com, where the Shopify stores' product
// JSON points. A store switched off there drops out on the next build. Exact
// matches only, no wildcards (anyone can register a *.myshopify.com name).
function enabledStoreHosts(yaml: string): string[] {
  const hosts = yaml
    .split(/^ {2}- slug: /m)
    .slice(1)
    .filter((block) => /^ {4}enabled: true\b/m.test(block))
    .flatMap((block) => block.match(/^ {4}allowed_hosts: \[(.*)\]/m)?.[1].split(',') ?? [])
    .map((host) => host.trim())
    // It goes into a security header, so nothing but a plain host name.
    .filter((host) => /^[a-z0-9.-]+$/.test(host));
  // A changed file layout must stop the build, not drop every photo.
  if (hosts.length === 0) throw new Error('No enabled store hosts found in config/retailers.yaml');
  return hosts;
}

export const IMAGE_HOSTS: readonly string[] = Array.from(
  new Set(['cdn.shopify.com', ...enabledStoreHosts(retailersYaml)])
);

/**
 * Returns `url` unchanged if it is an https URL on a listed image host, on the
 * default port and without credentials. Otherwise `null`, which callers treat
 * the same as a missing photo.
 */
export function safeImageUrl(url: string | null | undefined): string | null {
  if (!url) return null;

  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }

  if (parsed.protocol !== 'https:' || parsed.port || parsed.username || parsed.password) return null;
  if (!IMAGE_HOSTS.includes(parsed.hostname)) return null;

  return url;
}
