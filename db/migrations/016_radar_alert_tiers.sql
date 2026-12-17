-- Dead-ball alert tiers and final-grade write-back.
-- Run in the Supabase SQL editor. The API does not apply it.
-- tier is TIER_1 (close_ask >= 60, Telegram) or SUB_60 (logged, silent).
-- outcome and max_bid_after are filled when the game is graded.
-- max_bid_after is the highest radar_snapshots bid for that team
-- (kalshi_home_bid or kalshi_away_bid) with captured_at after sent_at.

ALTER TABLE radar_alerts_sent ADD COLUMN IF NOT EXISTS tier TEXT;
ALTER TABLE radar_alerts_sent ADD COLUMN IF NOT EXISTS outcome TEXT;
ALTER TABLE radar_alerts_sent ADD COLUMN IF NOT EXISTS max_bid_after INTEGER;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'radar_alerts_sent_tier_check'
    ) THEN
        ALTER TABLE radar_alerts_sent
            ADD CONSTRAINT radar_alerts_sent_tier_check
            CHECK (tier IS NULL OR tier IN ('TIER_1', 'SUB_60'));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'radar_alerts_sent_outcome_check'
    ) THEN
        ALTER TABLE radar_alerts_sent
            ADD CONSTRAINT radar_alerts_sent_outcome_check
            CHECK (outcome IS NULL OR outcome IN ('WON', 'LOST'));
    END IF;
END $$;
