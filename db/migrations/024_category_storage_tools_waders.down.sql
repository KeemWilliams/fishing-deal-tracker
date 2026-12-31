-- 024_category_storage_tools_waders.down.sql
-- Restores the 021 category set. Run it with the crawl paused and before 021's down.
--
-- A product the backfill moved from 'other' goes back to it. One created in a new category has
-- no earlier value, so this stops and changes nothing.
DO $$
DECLARE
  stuck bigint;
BEGIN
  UPDATE products SET category = 'other'
   WHERE category IN ('tackle_storage', 'tools', 'waders') AND original_category = 'other';

  SELECT count(*) INTO stuck FROM products
   WHERE category IN ('tackle_storage', 'tools', 'waders');
  IF stuck > 0 THEN
    RAISE EXCEPTION '% product(s) have a category 024 added; recategorise them first', stuck;
  END IF;

  ALTER TABLE products DROP CONSTRAINT IF EXISTS products_category_check;
  ALTER TABLE products ADD CONSTRAINT products_category_check CHECK (category IN
    ('rod', 'reel', 'combo', 'line', 'soft_bait', 'hard_bait', 'terminal',
     'net', 'electronics', 'kayak', 'apparel', 'other'));
END;
$$;
