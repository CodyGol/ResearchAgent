-- Migration 004: canonical NBA game identity
-- Run after 003_sports_week_scope.sql.
-- NFL rows leave both columns null. NBA rows set canonical_key and the league date.
-- A reschedule updates the same sports_events.id. The key does not change.

ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS canonical_key TEXT;
ALTER TABLE sports_events ADD COLUMN IF NOT EXISTS game_date DATE;

CREATE UNIQUE INDEX IF NOT EXISTS sports_events_canonical_key_key
    ON sports_events (canonical_key)
    WHERE canonical_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS sports_events_nba_game_date_idx
    ON sports_events (sport, game_date)
    WHERE sport = 'nba';
