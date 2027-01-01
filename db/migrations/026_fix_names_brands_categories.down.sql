-- 026_fix_names_brands_categories.down.sql
-- Puts the rows 026 changed back as they were, including anything a later crawl changed in
-- those columns. Brands 026 added are left in place. Run it with the crawl paused.
--
-- The *_before_026 tables are kept: they are the only copy of the earlier values. Drop them
-- by hand once the rows are checked.
--
-- If a product created since holds a row's old (brand, category, model_key), that row gets
-- its id as a model_key suffix and a warning names it.
DO $$
DECLARE
  r record;
  key text;
BEGIN
  IF to_regclass('products_before_026') IS NOT NULL THEN
    -- Free the keys these rows hold now, so they cannot block each other.
    UPDATE products p SET model_key = p.model_key || '~026~' || p.id
    FROM products_before_026 b WHERE p.id = b.product_id;
    FOR r IN SELECT * FROM products_before_026 ORDER BY product_id LOOP
      key := r.model_key;
      IF EXISTS (SELECT 1 FROM products q WHERE q.id <> r.product_id AND q.brand_id = r.brand_id
                   AND q.category = r.category AND q.model_key = key) THEN
        key := key || '-p' || r.product_id;
        RAISE WARNING 'product %: model_key % is taken, restored as %',
          r.product_id, r.model_key, key;
      END IF;
      UPDATE products SET
        name = r.name, original_name = r.original_name,
        category = r.category, original_category = r.original_category,
        brand_id = r.brand_id, model_key = key, is_hidden = r.is_hidden
      WHERE id = r.product_id;
    END LOOP;
  END IF;
  IF to_regclass('variant_labels_before_026') IS NOT NULL THEN
    UPDATE product_variants v SET label = b.label
    FROM variant_labels_before_026 b WHERE v.id = b.variant_id;
  END IF;
END;
$$;
