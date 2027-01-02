-- 027_seed_mudhole.down.sql
-- Rollback DISABLES Mud Hole and deletes nothing. Once it has been crawled, its
-- listings, offers, price history and deals reference the retailer row, so a
-- DELETE would fail on foreign keys. Safe to run again.
--
-- To roll back:
--   1. Set `enabled: false` for mudhole in config/retailers.yaml and deploy. This
--      is what stops the crawl and takes the store out of the published files:
--      both read the config, not these columns.
--   2. psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/027_seed_mudhole.down.sql
--
-- To bring it back: set `enabled: true` in the config and run the two UPDATEs
-- below with `true`. Re-running the up migration does not re-enable it.

BEGIN;
UPDATE discovery_pages SET enabled = false
WHERE retailer_id IN (SELECT id FROM retailers WHERE slug = 'mudhole');
UPDATE retailers SET enabled = false WHERE slug = 'mudhole';
COMMIT;
