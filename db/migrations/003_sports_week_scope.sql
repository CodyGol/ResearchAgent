-- Migration 003: week scope on sports events
-- Run after 002_sports_quotes.sql. Existing NBA rows stay null.
-- NFL Week 7 rows set season_year, season_type, and week together.

ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS season_year INTEGER;
ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS season_type TEXT;
ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS week INTEGER;
ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS site TEXT;
ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS neutral_site BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE sports_events DROP CONSTRAINT IF EXISTS sports_events_week_scope_chk;
ALTER TABLE sports_events ADD CONSTRAINT sports_events_week_scope_chk CHECK (
    (season_year IS NULL AND season_type IS NULL AND week IS NULL)
    OR (
        season_year IS NOT NULL
        AND season_type IN ('preseason', 'regular', 'postseason')
        AND week BETWEEN 1 AND 22
    )
);
