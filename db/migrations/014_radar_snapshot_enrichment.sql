-- Liquidity, the pre-game Kalshi ask, and shooting lines from the ESPN summary
-- already fetched by the radar tick.
-- Run in the Supabase SQL editor. The API does not apply it.
-- kalshi_volume already exists from 010b_kalshi_radar.sql.
-- Prices and contract counts are integers. Shooting lines are "14-32" text.
-- A missing Kalshi field or a pending migration leaves the new columns null.
-- The tick still writes the box score when these columns are absent.

ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_open_interest INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_open_home_ask INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_open_away_ask INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS away_fg TEXT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS home_fg TEXT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS away_ft TEXT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS home_ft TEXT;

ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_open_interest INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_open_home_ask INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_open_away_ask INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS away_fg TEXT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS home_fg TEXT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS away_ft TEXT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS home_ft TEXT;
