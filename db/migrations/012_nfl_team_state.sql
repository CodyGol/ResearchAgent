-- Migration 012: 2026 NFL team state for the ATS leaderboard.
-- Run in the Supabase SQL editor. The API does not apply it.
-- RLS is enabled with no policies. The service role bypasses it.
-- This table is separate from nba_team_state.

CREATE TABLE IF NOT EXISTS nfl_team_state (
    team_abbr TEXT PRIMARY KEY,
    espn_team_id TEXT NOT NULL,
    team_name TEXT NOT NULL,
    wins INT,
    losses INT,
    ties INT DEFAULT 0,
    win_pct NUMERIC,
    point_diff NUMERIC,
    streak TEXT,
    ats_wins INT,
    ats_losses INT,
    ats_pushes INT,
    ats_win_pct NUMERIC,
    ats_margin NUMERIC,
    ats_roi_pct NUMERIC,
    state_tag TEXT NOT NULL CHECK (state_tag IN ('PAPER_TIGER', 'SURGING', 'SLUMPING', 'STEADY')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE nfl_team_state ENABLE ROW LEVEL SECURITY;

-- The existing daily job that posts to /internal/radar/sync-team-state
-- also refreshes this table. A failure here does not fail the NBA sync.
