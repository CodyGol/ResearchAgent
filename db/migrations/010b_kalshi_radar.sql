-- Kalshi prices stamped on each radar snapshot and alert.
-- Run in the Supabase SQL editor. The API does not apply it.
-- The same columns on radar_games hold the last tick's book so /api/radar can
-- show it for every game on the slate, including games that have not tipped.
-- Prices are integer cents (0–100). Volume is contracts traded, summed across
-- the home and away moneyline. A missing Kalshi response leaves the columns null.
-- The tick still writes the box score if these columns are not present yet.

ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_home_ticker TEXT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_home_bid INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_home_ask INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_away_ticker TEXT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_away_bid INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_away_ask INT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS kalshi_volume INT;

ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_home_ticker TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_home_bid INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_home_ask INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_away_ticker TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_away_bid INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_away_ask INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS kalshi_volume INT;

ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_home_ticker TEXT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_home_bid INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_home_ask INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_away_ticker TEXT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_away_bid INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_away_ask INT;
ALTER TABLE radar_games ADD COLUMN IF NOT EXISTS kalshi_volume INT;
