-- 022_private_deals.up.sql
-- Deals built from owner-viewed browser captures (page_captures) of stores that block automated
-- access. Legal review: these must NEVER be republished on the public site.
--
-- A separate table rather than a flag on `deals`: a `deals` row needs listings, offers and
-- price_observations rows, which feed public reference prices, product pages and price history,
-- and a capture is a claim, never an observation (020_page_captures). Nothing in fpt/export/
-- reads this table. Additive and idempotent.

CREATE TABLE IF NOT EXISTS private_deals (
  id bigserial PRIMARY KEY,
  pub_id text UNIQUE NOT NULL DEFAULT ('pdl_' || fpt_generate_ulid()),
  capture_id bigint NOT NULL REFERENCES page_captures(id),  -- latest capture applied
  store_slug text NOT NULL CHECK (store_slug ~ '^[a-z0-9_]+$'),
  product_url text NOT NULL CHECK (product_url ~ '^https://'),
  variant_label text NOT NULL DEFAULT '',
  title text NOT NULL,
  brand text,
  category text NOT NULL,
  price_cents int NOT NULL CHECK (price_cents > 0),
  -- The store's own was/MSRP price. A claim: never verified against our history.
  claimed_reference_cents int NOT NULL CHECK (claimed_reference_cents > price_cents),
  claimed_reference_kind text NOT NULL CHECK (claimed_reference_kind IN ('WAS', 'MSRP')),
  is_claimed_discount boolean NOT NULL DEFAULT true CHECK (is_claimed_discount),
  discount_pct numeric(5, 2) NOT NULL CHECK (discount_pct >= 0 AND discount_pct <= 100),
  -- Same thresholds as deals.discount_tier (021).
  discount_tier text GENERATED ALWAYS AS (
    CASE WHEN discount_pct >= 50 THEN 'MAIN' WHEN discount_pct >= 30 THEN 'SECOND' END
  ) STORED,
  status text NOT NULL CHECK (status IN ('ACTIVE', 'HELD', 'REJECTED', 'EXPIRED')),
  status_reason text,
  image_url text CHECK (image_url ~ '^https://'),
  listing_url text CHECK (listing_url ~ '^https://'),
  retailer_product_code text,
  category_label text,
  flag_label text,
  price_source text CHECK (price_source IN ('dom', 'jsonld')),
  held_since timestamptz,
  first_seen_at timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (store_slug, product_url, variant_label)
);

CREATE OR REPLACE TRIGGER trg_private_deals_updated_at
  BEFORE UPDATE ON private_deals FOR EACH ROW EXECUTE FUNCTION fpt_set_updated_at();

-- fpt_api (the capture intake) gets nothing here.
GRANT SELECT, INSERT, UPDATE ON private_deals TO fpt_job;
GRANT USAGE, SELECT ON private_deals_id_seq TO fpt_job;
GRANT UPDATE (status) ON page_captures TO fpt_job;
