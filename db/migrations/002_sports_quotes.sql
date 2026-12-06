-- Migration 002: NBA quote snapshots
-- Run in the Supabase SQL Editor after 001_evidence_foundation.sql.
-- Quotes are append-only. Retries conflict on observation_key and do not update prices.
-- Event rows may change status and start_time. A postponed game keeps its id.

CREATE TABLE IF NOT EXISTS sports_events (
    id TEXT PRIMARY KEY,
    sport TEXT NOT NULL CHECK (sport IN ('nba', 'nfl', 'soccer')),
    league TEXT NOT NULL,
    home_id TEXT NOT NULL,
    home_name TEXT NOT NULL,
    away_id TEXT NOT NULL,
    away_name TEXT NOT NULL,
    home_provider_ids JSONB NOT NULL DEFAULT '{}',
    away_provider_ids JSONB NOT NULL DEFAULT '{}',
    start_time TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('scheduled', 'in_progress', 'final', 'postponed', 'canceled', 'suspended')
    ),
    provider_ids JSONB NOT NULL DEFAULT '{}',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sports_quote_observations (
    id TEXT PRIMARY KEY,
    observation_key TEXT NOT NULL UNIQUE,
    event_id TEXT NOT NULL REFERENCES sports_events(id),
    market_type TEXT NOT NULL CHECK (
        market_type IN ('moneyline', 'match_result', 'spread', 'total', 'asian_handicap')
    ),
    side TEXT NOT NULL CHECK (side IN ('home', 'away', 'draw', 'over', 'under')),
    line TEXT,
    bookmaker TEXT NOT NULL,
    provider TEXT NOT NULL,
    provider_event_id TEXT,
    source_format TEXT NOT NULL CHECK (source_format IN ('decimal', 'american', 'fractional')),
    source_price TEXT NOT NULL,
    decimal_odds TEXT NOT NULL,
    captured_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT sports_quotes_line_chk CHECK (
        (market_type IN ('moneyline', 'match_result') AND line IS NULL)
        OR (market_type IN ('spread', 'total', 'asian_handicap') AND line IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_sports_quotes_contract
    ON sports_quote_observations (event_id, market_type, bookmaker, provider, line, captured_at);

CREATE TABLE IF NOT EXISTS sports_ingestion_runs (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('succeeded', 'partial', 'failed')),
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NOT NULL,
    fetched_count INTEGER NOT NULL CHECK (fetched_count >= 0),
    accepted_count INTEGER NOT NULL CHECK (accepted_count >= 0),
    rejected_count INTEGER NOT NULL CHECK (rejected_count >= 0),
    persisted_count INTEGER NOT NULL CHECK (persisted_count >= 0),
    duplicate_count INTEGER NOT NULL CHECK (duplicate_count >= 0),
    error TEXT,
    rejections JSONB NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_sports_ingestion_runs_finished
    ON sports_ingestion_runs (finished_at DESC);

-- RLS stays on and no policy is created. The backend uses the service-role key,
-- which bypasses RLS. anon and authenticated are denied. A policy named for the
-- service role is dropped so a previous PUBLIC policy cannot remain.
ALTER TABLE sports_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE sports_quote_observations ENABLE ROW LEVEL SECURITY;
ALTER TABLE sports_ingestion_runs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Allow all operations for service role" ON sports_events;
DROP POLICY IF EXISTS "Allow all operations for service role" ON sports_quote_observations;
DROP POLICY IF EXISTS "Allow all operations for service role" ON sports_ingestion_runs;
