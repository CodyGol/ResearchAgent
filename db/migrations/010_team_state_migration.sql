-- Migration 010: NBA team state for the live radar.
-- Run in the Supabase SQL editor. The API does not apply it.
-- RLS is enabled with no policies: anon and authenticated roles cannot read or write.
-- The service role (SUPABASE_KEY on the API) bypasses RLS.
--
-- One row per club. POST /internal/radar/sync-team-state replaces the numbers.
-- team_abbr is the leaderboard tricode (GSW, NYK, NOP, SAS, UTA, WAS).
-- Radar games still store ESPN abbreviations. The read path maps those aliases.
-- point_diff is the season average point differential (ESPN "differential"), the figure
-- the paper-tiger rule compares with 1.0. ATS columns stay null when ESPN has no record.

CREATE TABLE IF NOT EXISTS nba_team_state (
    team_abbr TEXT PRIMARY KEY,
    espn_team_id TEXT NOT NULL,
    team_name TEXT NOT NULL,
    wins INT,
    losses INT,
    win_pct NUMERIC,
    point_diff NUMERIC,
    streak TEXT,
    l10_wins INT,
    l10_losses INT,
    ats_wins INT,
    ats_losses INT,
    ats_pushes INT,
    ats_win_pct NUMERIC,
    ats_roi_pct NUMERIC,
    state_tag TEXT NOT NULL CHECK (state_tag IN ('PAPER_TIGER', 'SURGING', 'SLUMPING', 'STEADY')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE nba_team_state ENABLE ROW LEVEL SECURITY;

-- Daily refresh at 10:00 UTC (02:00 PST). Enable pg_cron and pg_net in the dashboard first.
-- Replace the host and secret. Do not commit a real secret.
--
-- select cron.schedule(
--   'nba-team-state-sync',
--   '0 10 * * *',
--   $$
--   select net.http_post(
--     url := 'https://YOUR_CLOUD_RUN_HOST/internal/radar/sync-team-state',
--     headers := jsonb_build_object(
--       'Content-Type', 'application/json',
--       'X-Radar-Secret', 'YOUR_RADAR_SECRET'
--     ),
--     body := '{}'::jsonb,
--     timeout_milliseconds := 60000
--   ) as request_id;
--   $$
-- );
