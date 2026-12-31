-- 023_seed_clearance_shopify_stores.down.sql
DELETE FROM discovery_pages WHERE retailer_id IN (
  SELECT id FROM retailers WHERE slug IN ('fishermenssource', 'thornebros', 'mossycreek', 'paddleva')
);
DELETE FROM retailers WHERE slug IN ('fishermenssource', 'thornebros', 'mossycreek', 'paddleva');
