-- 022_private_deals.down.sql
-- Drops the private deals and puts their captures back in the queue, so re-applying rebuilds
-- them. To re-apply, delete version '022' from schema_migrations.
UPDATE page_captures SET status = 'PENDING_REVIEW' WHERE status IN ('LINKED', 'IGNORED');
DROP TABLE IF EXISTS private_deals;
REVOKE UPDATE (status) ON page_captures FROM fpt_job;
