-- 025_sportsmans_clearance_pages.down.sql
UPDATE discovery_pages SET page_type = 'CATALOG_LISTING'
WHERE page_type = 'CLEARANCE_LISTING'
  AND retailer_id IN (SELECT id FROM retailers WHERE slug IN ('sportsmans_warehouse', 'sportsmans_guide'));
