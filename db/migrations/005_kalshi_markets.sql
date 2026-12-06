-- Migration 005: Kalshi NBA contracts and append-only snapshots
-- Run after 004_nba_game_identity.sql.
-- Sportsbook quotes stay in sports_quote_observations. These tables store
-- contract cents and contract depth, which are not decimal sportsbook odds.
-- Snapshots are insert-only. RLS is enabled and no client policy is created.

CREATE TABLE IF NOT EXISTS kalshi_contracts (
    ticker TEXT PRIMARY KEY,
    event_ticker TEXT NOT NULL,
    series_ticker TEXT NOT NULL,
    sports_event_id TEXT NOT NULL REFERENCES sports_events(id),
    yes_team_id TEXT NOT NULL,
    no_team_id TEXT NOT NULL,
    game_date DATE NOT NULL,
    status TEXT NOT NULL,
    rules_primary TEXT NOT NULL,
    rules_secondary TEXT NOT NULL DEFAULT '',
    close_time TIMESTAMPTZ,
    discovered_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT kalshi_contracts_rules_chk CHECK (length(btrim(rules_primary)) > 0),
    CONSTRAINT kalshi_contracts_teams_chk CHECK (yes_team_id <> no_team_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS kalshi_contracts_event_yes_key
    ON kalshi_contracts (sports_event_id, yes_team_id);

CREATE TABLE IF NOT EXISTS kalshi_book_snapshots (
    id TEXT PRIMARY KEY,
    snapshot_key TEXT NOT NULL UNIQUE,
    contract_ticker TEXT NOT NULL REFERENCES kalshi_contracts(ticker),
    captured_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL,
    yes_bid_dollars TEXT,
    yes_ask_dollars TEXT,
    no_bid_dollars TEXT,
    no_ask_dollars TEXT,
    yes_bid_size TEXT,
    yes_ask_size TEXT,
    depth JSONB NOT NULL,
    source TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS kalshi_book_snapshots_contract_time_idx
    ON kalshi_book_snapshots (contract_ticker, captured_at);

CREATE TABLE IF NOT EXISTS kalshi_trade_snapshots (
    trade_id TEXT PRIMARY KEY,
    contract_ticker TEXT NOT NULL REFERENCES kalshi_contracts(ticker),
    traded_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL,
    yes_price_dollars TEXT NOT NULL,
    count_fp TEXT NOT NULL,
    taker_side TEXT
);

CREATE INDEX IF NOT EXISTS kalshi_trade_snapshots_contract_time_idx
    ON kalshi_trade_snapshots (contract_ticker, traded_at);

CREATE TABLE IF NOT EXISTS kalshi_match_rejections (
    id TEXT PRIMARY KEY,
    contract_ticker TEXT NOT NULL,
    event_ticker TEXT,
    reason TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb
);

ALTER TABLE kalshi_contracts ENABLE ROW LEVEL SECURITY;
ALTER TABLE kalshi_book_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE kalshi_trade_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE kalshi_match_rejections ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Allow all operations for service role" ON kalshi_contracts;
DROP POLICY IF EXISTS "Allow all operations for service role" ON kalshi_book_snapshots;
DROP POLICY IF EXISTS "Allow all operations for service role" ON kalshi_trade_snapshots;
DROP POLICY IF EXISTS "Allow all operations for service role" ON kalshi_match_rejections;
