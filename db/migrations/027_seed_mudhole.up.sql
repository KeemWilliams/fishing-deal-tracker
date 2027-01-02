-- 027_seed_mudhole.up.sql
-- Mud Hole (rod-building supplies), one clearance collection read through
-- fpt/adapters/_shopify_collection.py. Same shape as 023; idempotent. category_hint
-- is 'other' because the collection is mixed.

INSERT INTO retailers (slug, name, base_url, adapter_slug, adapter_kind, enabled, policy, egress)
VALUES
  ('mudhole', 'Mud Hole', 'https://mudhole.com', 'mudhole',
   'page_scraper', true,
   '{"min_delay_s":10,"jitter_s":5,"max_requests_per_hour":90,"max_requests_per_day":1200,
     "reserved_share":{"CONFIRM":0.15,"HOT":0.15},"quiet_hours_utc":null,"timeout_s":30,
     "retry_on":[500,502,503,504,"timeout"],"max_retries":1,"retry_backoff_s":120,
     "breaker":{"consecutive_blocks":5,"block_rate_threshold":0.20,"block_rate_min_sample":20,
       "cooldown_hours":12,"disable_after_trips_in_48h":2},
     "user_agent_profile":"identified","tracked_url_cap":2500}'::jsonb,
   '{"mode":"DIRECT","proxy_url_env":null,"api_key_env":null}'::jsonb)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO discovery_pages (retailer_id, page_type, url, category_hint, interval_minutes, max_pages)
SELECT r.id, 'CLEARANCE_LISTING',
   'https://mudhole.com/collections/clearance/products.json', 'other', 240, 10
FROM retailers r WHERE r.slug = 'mudhole'
ON CONFLICT (retailer_id, url) DO NOTHING;
