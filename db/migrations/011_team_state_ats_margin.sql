-- Migration 011: 2026-27 ATS margin from TeamRankings.
-- Run in the Supabase SQL editor after 010. The API does not apply it.
-- RLS stays enabled with no policies. The service role bypasses it.

ALTER TABLE nba_team_state ADD COLUMN IF NOT EXISTS ats_margin NUMERIC;
