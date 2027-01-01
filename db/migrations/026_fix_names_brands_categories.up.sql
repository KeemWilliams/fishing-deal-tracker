-- 026_fix_names_brands_categories.up.sql
-- Data only. Corrects rows stored wrong and deletes nothing; price observations are not
-- touched and slugs do not change. Safe to run again: a second run changes nothing.
--
-- 1. Early code named a product after its first variant ("Left", "7'"). The store's title,
--    kept on the listing, replaces it. Only a name that is also one of the product's variant
--    labels (or "Default Title") is replaced.
-- 2. A variant labelled "Default Title" takes the product's name.
-- 3. A product stored as "Unknown" takes the brand its listings recorded, when they agree.
-- 4. Products filed wrong are moved, by slug, and only if still in the wrong category. A
--    crawl never moves a product out of a specific category, so this cannot be left to it.
--
-- The rows as they were are kept in *_before_026, which also records what was moved so
-- `fpt backfill-categories` leaves it there. The down file keeps them.

CREATE TABLE IF NOT EXISTS products_before_026 (
  product_id bigint PRIMARY KEY,
  name text NOT NULL, original_name text,
  category text NOT NULL, original_category text,
  brand_id int NOT NULL, model_key text NOT NULL, is_hidden boolean NOT NULL,
  moved_to text
);
CREATE TABLE IF NOT EXISTS variant_labels_before_026 (
  variant_id bigint PRIMARY KEY,
  label text NOT NULL
);
GRANT SELECT ON products_before_026 TO fpt_job;

DO $$
DECLARE
  r record;
  new_brand int;
BEGIN
  -- (1) Names.
  FOR r IN
    WITH title AS (
      SELECT DISTINCT ON (v.product_id) v.product_id, btrim(l.title_raw) AS title
      FROM listings l JOIN product_variants v ON v.id = l.variant_id
      WHERE lower(btrim(l.title_raw)) NOT IN ('', 'default', 'default title')
      ORDER BY v.product_id, l.id
    )
    SELECT p.id, t.title FROM products p JOIN title t ON t.product_id = p.id
    WHERE p.name <> t.title AND (
      lower(p.name) = 'default title'
      -- A label step (2) wrote says nothing about how the name was chosen.
      OR EXISTS (SELECT 1 FROM product_variants v WHERE v.product_id = p.id AND v.label = p.name
                   AND NOT EXISTS (SELECT 1 FROM variant_labels_before_026 b
                                   WHERE b.variant_id = v.id)))
  LOOP
    INSERT INTO products_before_026 (product_id, name, original_name, category,
        original_category, brand_id, model_key, is_hidden)
      SELECT id, name, original_name, category, original_category, brand_id, model_key, is_hidden
      FROM products WHERE id = r.id ON CONFLICT DO NOTHING;
    UPDATE products SET original_name = COALESCE(original_name, name), name = r.title
     WHERE id = r.id;
  END LOOP;

  -- (2) Labels.
  FOR r IN
    SELECT v.id, v.label, p.name FROM product_variants v JOIN products p ON p.id = v.product_id
    WHERE lower(v.label) = 'default title' AND lower(p.name) <> 'default title'
  LOOP
    INSERT INTO variant_labels_before_026 VALUES (r.id, r.label) ON CONFLICT DO NOTHING;
    UPDATE product_variants SET label = r.name WHERE id = r.id;
  END LOOP;

  -- (3) Brands. name_key is built as fpt.store.catalog builds it.
  FOR r IN
    SELECT p.id, min(btrim(l.brand_raw)) AS brand,
           min(btrim(regexp_replace(lower(l.brand_raw), '[^a-z0-9]+', '_', 'g'), '_')) AS key
    FROM products p
    JOIN brands b ON b.id = p.brand_id AND b.name_key = 'unknown'
    JOIN product_variants v ON v.product_id = p.id
    JOIN listings l ON l.variant_id = v.id
    WHERE btrim(regexp_replace(lower(l.brand_raw), '[^a-z0-9]+', '_', 'g'), '_')
          NOT IN ('', 'unknown')
    GROUP BY p.id
    HAVING count(DISTINCT btrim(regexp_replace(lower(l.brand_raw), '[^a-z0-9]+', '_', 'g'), '_')) = 1
  LOOP
    INSERT INTO brands (name, name_key) VALUES (r.brand, r.key) ON CONFLICT (name_key) DO NOTHING;
    SELECT id INTO new_brand FROM brands WHERE name_key = r.key;
    INSERT INTO products_before_026 (product_id, name, original_name, category,
        original_category, brand_id, model_key, is_hidden)
      SELECT id, name, original_name, category, original_category, brand_id, model_key, is_hidden
      FROM products WHERE id = r.id ON CONFLICT DO NOTHING;
    UPDATE products p SET
      brand_id = new_brand,
      model_key = CASE WHEN EXISTS (
          SELECT 1 FROM products q WHERE q.id <> p.id AND q.brand_id = new_brand
            AND q.category = p.category AND q.model_key = p.model_key
        ) THEN p.model_key || '-p' || p.id ELSE p.model_key END
    WHERE p.id = r.id;
  END LOOP;

  -- (4) Categories.
  FOR r IN
    SELECT p.id, fix.to_category FROM (VALUES
      ('300g-10-1-2oz-zebra-glow-butterfly-flat-fall',
       'other', 'hard_bait'),
      ('tzbfcc66ma-terez-bw-bfc-cast',
       'other', 'rod'),
      ('tzbw48mhfruba-terez-bw-full-roller-uni-butt',
       'other', 'rod'),
      ('blast-bone-jr-blast-bone-jr',
       'other', 'hard_bait'),
      ('drift-fry-4-0-drift-fry-4-0',
       'other', 'hard_bait'),
      ('drift-fry-5-2-drift-fry-5-2',
       'other', 'hard_bait'),
      ('dunkle-dunkle',
       'other', 'hard_bait'),
      ('mc-60-sr-mc-60-sr',
       'other', 'hard_bait'),
      ('spro-kgb-chad-shad-180-spro-kgb-chad-shad-180',
       'other', 'hard_bait'),
      ('savage-gear-sucker-prop-musky-bait-10in-savage-gear-sucker-prop-musky-bait-10in',
       'other', 'hard_bait'),
      ('scientific-anglers-amplitude-trout-taper-scientific-anglers-amplitude-trout-taper',
       'other', 'line'),
      ('hi-vis-yellow-150-yards-40-lb-power-pro-braided-line',
       'other', 'line'),
      ('trojan-12-volt-marine-rv-deep-cycle-flooded-battery-wet-lead-acid-battery-trojan-12-volt-marine-rv-deep-cycle-flooded-battery-wet-lead-acid-battery',
       'other', 'electronics'),
      ('trojan-motive-scs200-battery-trojan-motive-scs200-battery',
       'other', 'electronics'),
      ('trojan-motive-scs225-battery-trojan-motive-scs225-battery',
       'other', 'electronics'),
      ('eskimo-e40-electric-ice-fishing-auger-battery-eskimo-e40-electric-ice-fishing-auger-battery',
       'other', 'electronics'),
      ('humminbird-pc-10-power-cable-humminbird-pc-10-power-cable',
       'other', 'electronics'),
      ('marcum-universal-sla-charger-with-sae-plug-marine-electronic-accessory-marcum-universal-sla-charger-with-sae-plug-marine-electronic-accessory',
       'other', 'electronics'),
      ('minn-kota-on-board-precision-charger-minn-kota-on-board-precision-charger',
       'other', 'electronics'),
      ('norsk-lithium-ion-battery-charger-w-quick-connect-harness-norsk-lithium-ion-battery-charger-w-quick-connect-harness',
       'other', 'electronics'),
      ('lew-s-mach-hatchpack-lew-s-mach-hatchpack',
       'other', 'tackle_storage'),
      ('lost-creek-teardrop-float-tube-lost-creek-teardrop-float-tube',
       'soft_bait', 'other'),
      ('bubba-hook-extractor-12in-bubba-hook-extractor-12in',
       'terminal', 'tools'),
      ('lost-creek-soft-grip-hook-file-and-forcep-lost-creek-soft-grip-hook-file-and-forcep',
       'terminal', 'tools'),
      ('p-line-fishing-tool-combo-kit-8pc-p-line-fishing-tool-combo-kit-8pc',
       'combo', 'tools'),
      ('cold-snap-maki-plastic-craigi-xl-ice-fishing-lure-cold-snap-maki-plastic-craigi-xl-ice-fishing-lure',
       'terminal', 'soft_bait'),
      ('evergreen-last-ace-140-line-thru-evergreen-last-ace-140-line-thru',
       'line', 'soft_bait'),
      ('berkley-haul-of-fame-bass-bait-box-kit-assorted-39-piece-berkley-haul-of-fame-bass-bait-box-kit-assorted-39-piece',
       'tackle_storage', 'soft_bait'),
      ('berkley-haul-of-fame-saltwater-bait-box-kit-assorted-42-piece-berkley-haul-of-fame-saltwater-bait-box-kit-assorted-42-piece',
       'tackle_storage', 'soft_bait'),
      ('berkley-haul-of-fame-walleye-bait-box-kit-assorted-56-piece-berkley-haul-of-fame-walleye-bait-box-kit-assorted-56-piece',
       'tackle_storage', 'hard_bait')
    ) AS fix(slug, from_category, to_category)
    JOIN products p ON p.slug = fix.slug AND p.category = fix.from_category
  LOOP
    INSERT INTO products_before_026 (product_id, name, original_name, category,
        original_category, brand_id, model_key, is_hidden)
      SELECT id, name, original_name, category, original_category, brand_id, model_key, is_hidden
      FROM products WHERE id = r.id ON CONFLICT DO NOTHING;
    UPDATE products_before_026 SET moved_to = r.to_category WHERE product_id = r.id;
    UPDATE products p SET
      original_category = COALESCE(p.original_category, p.category),
      category = r.to_category,
      is_hidden = (r.to_category = 'apparel'),
      model_key = CASE WHEN EXISTS (
          SELECT 1 FROM products q WHERE q.id <> p.id AND q.brand_id = p.brand_id
            AND q.category = r.to_category AND q.model_key = p.model_key
        ) THEN p.model_key || '-p' || p.id ELSE p.model_key END
    WHERE p.id = r.id;
  END LOOP;
END;
$$;
