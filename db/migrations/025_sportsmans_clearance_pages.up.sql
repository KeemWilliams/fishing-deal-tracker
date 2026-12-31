-- 025_sportsmans_clearance_pages.up.sql
-- Both Sportsman's crawl pages are clearance grids but were seeded (019) as
-- CATALOG_LISTING, so their rows were stored off clearance and the store's
-- was-price could never back a deal. Data only; safe to re-run.

UPDATE discovery_pages SET page_type = 'CLEARANCE_LISTING'
WHERE page_type = 'CATALOG_LISTING'
  AND retailer_id IN (SELECT id FROM retailers WHERE slug IN ('sportsmans_warehouse', 'sportsmans_guide'));
