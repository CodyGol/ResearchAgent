-- Migration 009: NBA Live Radar.
-- Run in the Supabase SQL editor. The API does not apply it.
-- RLS is enabled with no policies: anon and authenticated roles cannot read or write.
-- The service role (SUPABASE_KEY on the API) bypasses RLS.
--
-- radar_games is replaced each tick with today's scoreboard. radar_snapshots and
-- radar_alerts are append-only. Alerts expire 10 minutes after they are written;
-- the tick skips a (game_id, rule_type) while expires_at is still in the future.

CREATE TABLE IF NOT EXISTS radar_games (
    game_id TEXT PRIMARY KEY,
    away_team TEXT NOT NULL,
    home_team TEXT NOT NULL,
    away_score INT NOT NULL DEFAULT 0,
    home_score INT NOT NULL DEFAULT 0,
    period INT NOT NULL DEFAULT 0,
    clock TEXT NOT NULL DEFAULT '',
    game_status INT NOT NULL CHECK (game_status IN (1, 2, 3)),
    pregame_favorite TEXT NULL,
    pregame_spread DOUBLE PRECISION NULL,
    away_3pt TEXT NOT NULL DEFAULT '',
    home_3pt TEXT NOT NULL DEFAULT '',
    away_to INT NOT NULL DEFAULT 0,
    home_to INT NOT NULL DEFAULT 0,
    current_run_text TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS radar_snapshots (
    id BIGSERIAL PRIMARY KEY,
    game_id TEXT NOT NULL,
    away_score INT NOT NULL,
    home_score INT NOT NULL,
    period INT NOT NULL,
    clock TEXT NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS radar_snapshots_game_captured
    ON radar_snapshots (game_id, captured_at DESC);

CREATE TABLE IF NOT EXISTS radar_alerts (
    id BIGSERIAL PRIMARY KEY,
    game_id TEXT NOT NULL,
    rule_type TEXT NOT NULL CHECK (rule_type IN ('BUY_LOW_FAV', 'SCORING_RUN')),
    headline TEXT NOT NULL,
    context_line TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '10 minutes')
);

CREATE INDEX IF NOT EXISTS radar_alerts_game_expires
    ON radar_alerts (game_id, expires_at DESC);

ALTER TABLE radar_games ENABLE ROW LEVEL SECURITY;
ALTER TABLE radar_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE radar_alerts ENABLE ROW LEVEL SECURITY;

-- 30-second tick. Enable pg_cron and pg_net in the Supabase dashboard first.
-- Replace the host and secret. Do not commit a real secret.
--
-- select cron.schedule(
--   'nba-radar-tick',
--   '30 seconds',
--   $$
--   select net.http_post(
--     url := 'https://YOUR_CLOUD_RUN_HOST/internal/radar/tick',
--     headers := jsonb_build_object(
--       'Content-Type', 'application/json',
--       'X-Radar-Secret', 'YOUR_RADAR_SECRET'
--     ),
--     body := '{}'::jsonb,
--     timeout_milliseconds := 20000
--   ) as request_id;
--   $$
-- );
