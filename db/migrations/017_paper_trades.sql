-- Paper-trade ledger for the six frozen radar strategies.
-- Run in the Supabase SQL editor. The API does not apply it.
-- One row per strategy, game, team, and entry mode. RLS stays on with no
-- policies, so the anon key cannot read or write this table.

CREATE TABLE IF NOT EXISTS paper_trades (
    id BIGSERIAL PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    game_id TEXT NOT NULL,
    team TEXT NOT NULL,
    tier TEXT NOT NULL,
    window_type TEXT,
    entry_mode TEXT NOT NULL,
    status TEXT NOT NULL,
    signal_at TIMESTAMPTZ NOT NULL,
    signal_period INT NOT NULL,
    target_entry_price INT NOT NULL,
    fill_entry_price INT,
    filled_at TIMESTAMPTZ,
    tp_cents INT,
    tp_price INT,
    exit_price INT,
    exited_at TIMESTAMPTZ,
    max_bid_after INT,
    min_ask_5m INT,
    entry_fee_c NUMERIC(6,2) DEFAULT 0,
    exit_fee_c NUMERIC(6,2) DEFAULT 0,
    net_pnl_c NUMERIC(8,2),
    outcome TEXT,
    CONSTRAINT paper_trades_strategy_game_team_mode
        UNIQUE (strategy_id, game_id, team, entry_mode),
    CONSTRAINT paper_trades_strategy_check
        CHECK (strategy_id IN ('T1_HOLD', 'T1_TP10', 'T1_TP15', 'T1_TP20', 'SUB60_HOLD', 'SUB60_TP15')),
    CONSTRAINT paper_trades_entry_mode_check
        CHECK (entry_mode IN ('TAKER', 'MAKER')),
    CONSTRAINT paper_trades_status_check
        CHECK (status IN ('PENDING_ENTRY', 'OPEN', 'CLOSED_TP', 'CLOSED_SETTLED', 'EXPIRED')),
    CONSTRAINT paper_trades_outcome_check
        CHECK (outcome IS NULL OR outcome IN ('WON', 'LOST')),
    CONSTRAINT paper_trades_tp_cents_check
        CHECK (tp_cents IS NULL OR tp_cents IN (10, 15, 20))
);

CREATE INDEX IF NOT EXISTS paper_trades_game_status
    ON paper_trades (game_id, status);

ALTER TABLE paper_trades ENABLE ROW LEVEL SECURITY;
