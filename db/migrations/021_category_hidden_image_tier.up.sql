-- 021_category_hidden_image_tier.up.sql
-- Columns for plan step 2c (knowledge/plans/fishing-tracker-real-clearance-fix-plan.md):
-- wider category set, hide flag, product photo, main vs 30-49.99% tier. Additive; no data is
-- classified here.
--
-- Locks: ACCESS EXCLUSIVE on products, listings and deals. products/listings changes are
-- metadata-only apart from a short check scan; the generated column rewrites deals. All three
-- tables are small (hundreds to low thousands of rows).

-- (1) Category: widen the CHECK from 003 (a superset, so existing rows stay valid).
-- Guarded on 'apparel' so a re-run never narrows a set a later migration has widened.
-- 'other' is also "accessories". 'apparel' exists so clothing can be classified and hidden.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'products_category_check' AND conrelid = 'products'::regclass
      AND pg_get_constraintdef(oid) LIKE '%apparel%'
  ) THEN
    ALTER TABLE products DROP CONSTRAINT IF EXISTS products_category_check;
    ALTER TABLE products ADD CONSTRAINT products_category_check CHECK (category IN
      ('rod', 'reel', 'combo', 'line', 'soft_bait', 'hard_bait', 'terminal',
       'net', 'electronics', 'kayak', 'apparel', 'other'));
  END IF;
END;
$$;

-- (2) Hide flag. A flag rather than a delete: price history hangs off the product.
ALTER TABLE products ADD COLUMN IF NOT EXISTS is_hidden boolean NOT NULL DEFAULT false;

-- (3) Values as they were before the classification backfill. NULL = never changed.
ALTER TABLE products ADD COLUMN IF NOT EXISTS original_name text;
ALTER TABLE products ADD COLUMN IF NOT EXISTS original_category text;

-- (4) Store photo, per listing: each store and variant (colour) has its own, and the feed
-- already joins the deal's listing. NULL = no photo; '' and http:// are refused.
ALTER TABLE listings ADD COLUMN IF NOT EXISTS image_url text
  CONSTRAINT listings_image_url_https CHECK (image_url ~ '^https://');

-- (5) Tier, derived from the deal's own discount so it cannot go stale when a price moves.
-- 50 and 30 mirror min_discount_pct and second_tier_min_discount_pct in config/deal_rules.yaml
-- (tests/integration/test_schema_021.py fails if they drift). Below 30: NULL, in neither tier.
ALTER TABLE deals ADD COLUMN IF NOT EXISTS discount_tier text GENERATED ALWAYS AS (
  CASE WHEN discount_pct >= 50 THEN 'MAIN' WHEN discount_pct >= 30 THEN 'SECOND' END
) STORED;
