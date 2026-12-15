-- Migration 013: stamp a signal receipt on radar_alerts.
-- Run in the Supabase SQL editor before deploying the API that writes these columns.
-- The tick still inserts the original alert if these columns are not there yet.
-- Rows stay after radar_games drops a finished game, so the 48-hour board can still name the club.

ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS team_abbr TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS opponent_abbr TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS pregame_favorite TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS pregame_spread DOUBLE PRECISION;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS away_team TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS home_team TEXT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS trigger_away_score INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS trigger_home_score INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS trigger_period INT;
ALTER TABLE radar_alerts ADD COLUMN IF NOT EXISTS trigger_clock TEXT;

CREATE INDEX IF NOT EXISTS radar_alerts_created ON radar_alerts (created_at DESC);
