-- 021_category_hidden_image_tier.down.sql
-- Restores backfilled names and categories from original_*, then drops the new columns and
-- puts back the 003 category set. All or nothing: it stops, changing nothing, if a product
-- created after the backfill still uses a new category (reassign those first), or if a
-- restored category collides with another product's (brand_id, category, model_key).
-- To re-apply afterwards, delete version '021' from schema_migrations.
DO $$
DECLARE
  leftover bigint;
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = 'products' AND column_name = 'original_category'
  ) THEN
    UPDATE products
       SET category = COALESCE(original_category, category), name = COALESCE(original_name, name)
     WHERE original_category IS NOT NULL OR original_name IS NOT NULL;
  END IF;

  SELECT count(*) INTO leftover FROM products
   WHERE category IN ('net', 'electronics', 'kayak', 'apparel');
  IF leftover > 0 THEN
    RAISE EXCEPTION '021 rollback stopped: % product(s) use a category that 020 does not allow', leftover;
  END IF;

  ALTER TABLE products DROP CONSTRAINT IF EXISTS products_category_check;
  ALTER TABLE products ADD CONSTRAINT products_category_check CHECK (category IN
    ('rod', 'reel', 'line', 'soft_bait', 'hard_bait', 'terminal', 'combo', 'other'));
  ALTER TABLE products DROP COLUMN IF EXISTS is_hidden,
    DROP COLUMN IF EXISTS original_name, DROP COLUMN IF EXISTS original_category;
  ALTER TABLE listings DROP COLUMN IF EXISTS image_url;
  ALTER TABLE deals DROP COLUMN IF EXISTS discount_tier;
END;
$$;
