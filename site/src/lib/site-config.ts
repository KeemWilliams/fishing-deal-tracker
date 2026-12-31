// Astro's base path, always ending in a trailing slash (e.g.
// '/fishing-deal-tracker/' on GitHub project Pages, '/' at a domain root).
// Every internal href/src in this site is built from this constant instead
// of a hardcoded leading slash, so the site works unchanged whether it's
// served from a domain root or a project sub-path -- see astro.config.mjs.
export const BASE_URL = import.meta.env.BASE_URL;

// Working name only. Product naming is undecided; this is the single place
// it lives so a rename later touches one constant instead of every page.
export const SITE_NAME = 'Tackle Deals';

export const SITE_TAGLINE = 'Marked-down fishing tackle, with half off and up listed first.';

// Minimum publishable discount. Mirrors config/deal_rules.yaml on the
// scraper side (fpt/deals). Kept here only for copy, never for filtering
// logic -- the feed itself only ever contains deals that already cleared
// this bar.
export const MIN_DISCOUNT_PCT = 50;

// Mirror config/deal_rules.yaml, for the copy on /how-we-verify/.
export const SECOND_LOOK_ABOVE_PCT = 85;
export const SECOND_LOOK_MIN_HOURS = 6;
export const REJECT_ABOVE_PCT = 95;
export const DEAL_STALE_HOURS = 36;
export const OWN_HISTORY_MIN_DAYS = 21;
export const OWN_HISTORY_MIN_SPAN_DAYS = 30;
export const CROSS_STORE_MAX_AGE_DAYS = 7;
