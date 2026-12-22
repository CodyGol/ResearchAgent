-- Paper-trader V2: CLOSED_TP outcome backfill, CLOSED_SL, new strategies,
-- and live box-score fields on radar_snapshots.
-- Run in the Supabase SQL editor before deploying. The API does not apply it.

UPDATE paper_trades
SET outcome = 'WON'
WHERE status = 'CLOSED_TP'
  AND (outcome IS NULL OR outcome <> 'WON');

ALTER TABLE paper_trades DROP CONSTRAINT IF EXISTS paper_trades_strategy_check;
ALTER TABLE paper_trades
    ADD CONSTRAINT paper_trades_strategy_check
    CHECK (strategy_id IN (
        'T1_HOLD',
        'T1_TP10',
        'T1_TP15',
        'T1_TP20',
        'T1_TP20_SL35',
        'SUB60_HOLD',
        'SUB60_TP15',
        'T1_Q2_BENCH',
        'T1_3PT_FADE',
        'DOG_SCALP_20C'
    ));

ALTER TABLE paper_trades DROP CONSTRAINT IF EXISTS paper_trades_status_check;
ALTER TABLE paper_trades
    ADD CONSTRAINT paper_trades_status_check
    CHECK (status IN (
        'PENDING_ENTRY',
        'OPEN',
        'CLOSED_TP',
        'CLOSED_SL',
        'CLOSED_SETTLED',
        'EXPIRED'
    ));

ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS home_starters_on_court INTEGER;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS away_starters_on_court INTEGER;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS home_3pt TEXT;
ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS away_3pt TEXT;
