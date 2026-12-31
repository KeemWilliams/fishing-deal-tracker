-- 024_category_storage_tools_waders.up.sql
-- Three more visible categories: tackle_storage, tools, waders. Additive; existing rows stay
-- valid and nothing is classified here (`fpt backfill-categories` does that).
--
-- Locks: ACCESS EXCLUSIVE on products for a short check scan.

-- Guarded on 'tackle_storage' so a re-run never narrows a set a later migration has widened.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'products_category_check' AND conrelid = 'products'::regclass
      AND pg_get_constraintdef(oid) LIKE '%tackle_storage%'
  ) THEN
    ALTER TABLE products DROP CONSTRAINT IF EXISTS products_category_check;
    ALTER TABLE products ADD CONSTRAINT products_category_check CHECK (category IN
      ('rod', 'reel', 'combo', 'line', 'soft_bait', 'hard_bait', 'terminal',
       'net', 'electronics', 'kayak', 'apparel', 'other',
       'tackle_storage', 'tools', 'waders'));
  END IF;
END;
$$;
