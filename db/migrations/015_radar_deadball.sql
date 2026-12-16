-- Dead-ball dedupe and a two-row baseline read.
-- Run in the Supabase SQL editor. The API does not apply it.
-- SUPABASE_KEY on the API must be the service_role key. RLS stays on with no
-- policies, so the anon key cannot read or write this table.
-- radar_snapshots stays flat. espn_state is pre, in, or post.
-- The function returns the closing pre-game row, the latest row, and one
-- aggregated peak-bid row. It does not ship the tape.

ALTER TABLE radar_snapshots ADD COLUMN IF NOT EXISTS espn_state TEXT;

CREATE TABLE IF NOT EXISTS radar_alerts_sent (
    id BIGSERIAL PRIMARY KEY,
    alert_key TEXT NOT NULL UNIQUE,
    game_id TEXT NOT NULL,
    window_type TEXT NOT NULL,
    team TEXT NOT NULL,
    close_ask INT,
    entry_ask INT,
    maker_bid INT,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS radar_alerts_sent_game
    ON radar_alerts_sent (game_id, sent_at DESC);

ALTER TABLE radar_alerts_sent ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION get_radar_baselines(p_game_ids text[])
RETURNS TABLE (
    game_id text,
    row_kind text,
    captured_at timestamptz,
    espn_state text,
    period int,
    clock text,
    kalshi_home_bid int,
    kalshi_home_ask int,
    kalshi_away_bid int,
    kalshi_away_ask int,
    kalshi_open_interest int
)
LANGUAGE sql
STABLE
SECURITY INVOKER
AS $$
    WITH pre_close AS (
        SELECT DISTINCT ON (s.game_id)
            s.game_id,
            'close'::text AS row_kind,
            s.captured_at,
            s.espn_state,
            s.period,
            s.clock,
            s.kalshi_home_bid,
            s.kalshi_home_ask,
            s.kalshi_away_bid,
            s.kalshi_away_ask,
            s.kalshi_open_interest
        FROM radar_snapshots s
        WHERE s.game_id = ANY(p_game_ids)
          AND s.espn_state = 'pre'
        ORDER BY s.game_id, s.captured_at DESC
    ),
    early_close AS (
        SELECT DISTINCT ON (s.game_id)
            s.game_id,
            'close'::text AS row_kind,
            s.captured_at,
            s.espn_state,
            s.period,
            s.clock,
            s.kalshi_home_bid,
            s.kalshi_home_ask,
            s.kalshi_away_bid,
            s.kalshi_away_ask,
            s.kalshi_open_interest
        FROM radar_snapshots s
        WHERE s.game_id = ANY(p_game_ids)
          AND NOT EXISTS (SELECT 1 FROM pre_close p WHERE p.game_id = s.game_id)
        ORDER BY s.game_id, s.captured_at ASC
    ),
    latest AS (
        SELECT DISTINCT ON (s.game_id)
            s.game_id,
            'latest'::text AS row_kind,
            s.captured_at,
            s.espn_state,
            s.period,
            s.clock,
            s.kalshi_home_bid,
            s.kalshi_home_ask,
            s.kalshi_away_bid,
            s.kalshi_away_ask,
            s.kalshi_open_interest
        FROM radar_snapshots s
        WHERE s.game_id = ANY(p_game_ids)
        ORDER BY s.game_id, s.captured_at DESC
    ),
    peak AS (
        SELECT
            e.game_id,
            'peak'::text AS row_kind,
            NULL::timestamptz AS captured_at,
            NULL::text AS espn_state,
            NULL::int AS period,
            NULL::text AS clock,
            MAX(s.kalshi_home_bid) FILTER (WHERE s.captured_at > e.sent_at)::int AS kalshi_home_bid,
            NULL::int AS kalshi_home_ask,
            MAX(s.kalshi_away_bid) FILTER (WHERE s.captured_at > e.sent_at)::int AS kalshi_away_bid,
            NULL::int AS kalshi_away_ask,
            NULL::int AS kalshi_open_interest
        FROM (
            SELECT game_id, MIN(sent_at) AS sent_at
            FROM radar_alerts_sent
            WHERE game_id = ANY(p_game_ids)
              AND window_type <> 'FINAL'
            GROUP BY game_id
        ) e
        LEFT JOIN radar_snapshots s ON s.game_id = e.game_id
        GROUP BY e.game_id
    )
    SELECT * FROM pre_close
    UNION ALL
    SELECT * FROM early_close
    UNION ALL
    SELECT * FROM latest
    UNION ALL
    SELECT * FROM peak;
$$;

REVOKE ALL ON FUNCTION get_radar_baselines(text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION get_radar_baselines(text[]) TO service_role;
