-- Migration 006: immutable NBA independent predictions and Elo snapshots
-- Run after 005_kalshi_markets.sql.
-- Rows are insert-only. A new model version is a new row, not an update.
-- These probabilities are not sportsbook or Kalshi prices.

CREATE TABLE IF NOT EXISTS nba_predictions (
    id TEXT PRIMARY KEY,
    canonical_game_id TEXT NOT NULL,
    predicted_at TIMESTAMPTZ NOT NULL,
    model_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    data_cutoff TIMESTAMPTZ,
    home_win_probability TEXT,
    away_win_probability TEXT,
    uncertainty TEXT NOT NULL,
    limitations JSONB NOT NULL DEFAULT '[]'::jsonb,
    feature_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL CHECK (status IN ('issued', 'abstained')),
    CONSTRAINT nba_predictions_probability_chk CHECK (
        (
            status = 'issued'
            AND home_win_probability IS NOT NULL
            AND away_win_probability IS NOT NULL
        )
        OR (
            status = 'abstained'
            AND home_win_probability IS NULL
            AND away_win_probability IS NULL
        )
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS nba_predictions_model_game_key
    ON nba_predictions (canonical_game_id, model_id, model_version, feature_version);

CREATE INDEX IF NOT EXISTS nba_predictions_predicted_at_idx
    ON nba_predictions (predicted_at);

CREATE TABLE IF NOT EXISTS nba_rating_snapshots (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL,
    as_of_game_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    rating TEXT NOT NULL,
    games_played INTEGER NOT NULL CHECK (games_played >= 0),
    season_start_year INTEGER NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS nba_rating_snapshots_key
    ON nba_rating_snapshots (team_id, as_of_game_id, model_version);

ALTER TABLE nba_predictions ENABLE ROW LEVEL SECURITY;
ALTER TABLE nba_rating_snapshots ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Allow all operations for service role" ON nba_predictions;
DROP POLICY IF EXISTS "Allow all operations for service role" ON nba_rating_snapshots;
