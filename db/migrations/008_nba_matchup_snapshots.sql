-- Migration 008: NBA matchup snapshots (team stats and the official injury report).
-- Run in the Supabase SQL editor. It is not applied by the collector or the API, and it does not touch
-- migration 007 or the research tables.
--
-- refresh_nba_slate.py inserts one row per kind per refresh with the service-role key. The read-only API
-- reads the newest row of each kind. Until this table exists the API returns null for those parts and
-- every other field is unchanged.
--
-- snapshot_id is a hash of kind, captured_at, and payload. The writer sends
-- "Prefer: resolution=ignore-duplicates", so sending the same snapshot twice stores it once.
-- RLS is enabled with no policies: anon and authenticated roles cannot read or write. The service role
-- bypasses RLS.

CREATE TABLE IF NOT EXISTS nba_matchup_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('team_stats', 'injuries')),
    captured_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object')
);

CREATE INDEX IF NOT EXISTS nba_matchup_snapshots_latest
    ON nba_matchup_snapshots (kind, captured_at DESC);

ALTER TABLE nba_matchup_snapshots ENABLE ROW LEVEL SECURITY;
