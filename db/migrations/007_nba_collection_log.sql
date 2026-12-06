-- Migration 007: append-only NBA prospective collection log.
-- Run in the Supabase SQL editor after the roles anon, authenticated, and
-- service_role already exist. This file does not alter research tables or the
-- NFL quote tables. It is not applied by the collector.
--
-- The payload column is the JSONL object. Decimal fields are JSON strings in
-- that object, matching model_dump(mode="json"). Typed columns are copies for
-- queries. A repeated identical payload is a duplicate. A repeated id with a
-- different payload is stored in nba_collection_conflicts and the original row
-- stays.
--
-- The two insert functions are SECURITY DEFINER. Their search_path lists
-- pg_temp last, and every table or function they use is schema-qualified.
-- A temporary object in the caller's session cannot capture the write.
-- Insertion locks the stored row after a primary-key collision, so every
-- different incoming payload is retained in nba_collection_conflicts.

CREATE OR REPLACE FUNCTION public.nba_collection_text(payload jsonb, key text, required boolean)
RETURNS text
LANGUAGE plpgsql
IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $nba$
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'nba collection payload must be a JSON object' USING ERRCODE = '22P02';
    END IF;
    IF NOT payload ? key OR payload->key = 'null'::pg_catalog.jsonb THEN
        IF required THEN
            RAISE EXCEPTION 'nba collection payload is missing %', key USING ERRCODE = '23502';
        END IF;
        RETURN NULL;
    END IF;
    IF pg_catalog.jsonb_typeof(payload->key) <> 'string' THEN
        RAISE EXCEPTION 'nba collection field % must be a JSON string', key USING ERRCODE = '22P02';
    END IF;
    RETURN payload->>key;
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_integer(payload jsonb, key text, required boolean)
RETURNS integer
LANGUAGE plpgsql
IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $nba$
DECLARE
    raw text;
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'nba collection payload must be a JSON object' USING ERRCODE = '22P02';
    END IF;
    IF NOT payload ? key OR payload->key = 'null'::pg_catalog.jsonb THEN
        IF required THEN
            RAISE EXCEPTION 'nba collection payload is missing %', key USING ERRCODE = '23502';
        END IF;
        RETURN NULL;
    END IF;
    IF pg_catalog.jsonb_typeof(payload->key) <> 'number' THEN
        RAISE EXCEPTION 'nba collection field % must be a JSON integer', key USING ERRCODE = '22P02';
    END IF;
    raw := payload->>key;
    IF raw !~ '^-?[0-9]+$' THEN
        RAISE EXCEPTION 'nba collection field % must be a JSON integer', key USING ERRCODE = '22P02';
    END IF;
    RETURN raw::integer;
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_boolean(payload jsonb, key text)
RETURNS boolean
LANGUAGE plpgsql
IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $nba$
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' THEN
        RAISE EXCEPTION 'nba collection payload must be a JSON object' USING ERRCODE = '22P02';
    END IF;
    IF NOT payload ? key OR pg_catalog.jsonb_typeof(payload->key) <> 'boolean' THEN
        RAISE EXCEPTION 'nba collection field % must be a JSON boolean', key USING ERRCODE = '23502';
    END IF;
    RETURN (payload->>key)::boolean;
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_time(payload jsonb, key text, required boolean)
RETURNS timestamptz
LANGUAGE plpgsql
IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $nba$
DECLARE
    raw text;
BEGIN
    raw := public.nba_collection_text(payload, key, required);
    IF raw IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN raw::timestamptz;
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_text_array(payload jsonb, key text)
RETURNS jsonb
LANGUAGE plpgsql
IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $nba$
DECLARE
    element jsonb;
BEGIN
    IF pg_catalog.jsonb_typeof(payload) <> 'object' OR NOT payload ? key OR pg_catalog.jsonb_typeof(payload->key) <> 'array' THEN
        RAISE EXCEPTION 'nba collection field % must be a JSON array of strings', key USING ERRCODE = '22P02';
    END IF;
    FOR element IN SELECT value FROM pg_catalog.jsonb_array_elements(payload->key)
    LOOP
        IF pg_catalog.jsonb_typeof(element) <> 'string' THEN
            RAISE EXCEPTION 'nba collection field % must be a JSON array of strings', key USING ERRCODE = '22P02';
        END IF;
    END LOOP;
    RETURN payload->key;
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_detail(payload jsonb)
RETURNS text
LANGUAGE plpgsql
IMMUTABLE
SET search_path = pg_catalog, public, pg_temp
AS $nba$
BEGIN
    IF NOT payload ? 'detail' OR payload->'detail' = 'null'::pg_catalog.jsonb THEN
        RETURN '';
    END IF;
    IF pg_catalog.jsonb_typeof(payload->'detail') <> 'string' THEN
        RAISE EXCEPTION 'nba collection field detail must be a JSON string' USING ERRCODE = '22P02';
    END IF;
    RETURN payload->>'detail';
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_reject_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $nba$
BEGIN
    RAISE EXCEPTION 'nba collection rows are append-only' USING ERRCODE = '55000';
END;
$nba$;

-- Retains one copy of an incoming payload that differs from the stored row.
-- The unique constraint collapses repeated identical payloads.
CREATE OR REPLACE FUNCTION public.nba_collection_store_conflict(
    record_kind text,
    record_id text,
    incoming jsonb
)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $nba$
BEGIN
    INSERT INTO public.nba_collection_conflicts (id, record_kind, record_id, incoming_payload)
    VALUES (
        pg_catalog.md5(record_kind || '|' || record_id || '|' || incoming::text),
        record_kind,
        record_id,
        incoming
    )
    ON CONFLICT ON CONSTRAINT nba_collection_conflicts_once DO NOTHING;
END;
$nba$;

CREATE TABLE IF NOT EXISTS nba_collection_observations (
    observation_id TEXT PRIMARY KEY,
    official_game_id TEXT NOT NULL,
    league_date TEXT NOT NULL,
    home_id TEXT NOT NULL,
    away_id TEXT NOT NULL,
    tipoff TIMESTAMPTZ NOT NULL,
    kind TEXT NOT NULL,
    market_type TEXT NOT NULL,
    status TEXT NOT NULL,
    "window" TEXT NOT NULL,
    comparable BOOLEAN NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    model_version TEXT,
    home_probability TEXT,
    away_probability TEXT,
    predicted_at TIMESTAMPTZ,
    bookmaker TEXT,
    home_american INTEGER,
    away_american INTEGER,
    home_no_vig TEXT,
    away_no_vig TEXT,
    best_home_american INTEGER,
    best_away_american INTEGER,
    provider_retrieved_at TIMESTAMPTZ,
    bookmaker_updated_at TIMESTAMPTZ,
    ticker TEXT,
    yes_team_id TEXT,
    yes_bid TEXT,
    no_bid TEXT,
    yes_ask TEXT,
    no_ask TEXT,
    yes_ask_size TEXT,
    no_ask_size TEXT,
    last_trade_yes TEXT,
    last_trade_at TIMESTAMPTZ,
    home_score INTEGER,
    away_score INTEGER,
    reconciled_at TIMESTAMPTZ,
    detail TEXT NOT NULL DEFAULT '',
    payload JSONB NOT NULL,
    CONSTRAINT nba_collection_observations_object_chk CHECK (jsonb_typeof(payload) = 'object'),
    CONSTRAINT nba_collection_observations_id_chk CHECK (payload->>'observation_id' = observation_id),
    CONSTRAINT nba_collection_observations_decimal_chk CHECK (
        (home_probability IS NULL OR home_probability ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (away_probability IS NULL OR away_probability ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (home_no_vig IS NULL OR home_no_vig ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (away_no_vig IS NULL OR away_no_vig ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (yes_bid IS NULL OR yes_bid ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (no_bid IS NULL OR no_bid ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (yes_ask IS NULL OR yes_ask ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (no_ask IS NULL OR no_ask ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (yes_ask_size IS NULL OR yes_ask_size ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (no_ask_size IS NULL OR no_ask_size ~ '^-?[0-9]+(\.[0-9]+)?$')
        AND (last_trade_yes IS NULL OR last_trade_yes ~ '^-?[0-9]+(\.[0-9]+)?$')
    )
);

CREATE INDEX IF NOT EXISTS nba_collection_observations_game_idx
    ON nba_collection_observations (official_game_id);
CREATE INDEX IF NOT EXISTS nba_collection_observations_observed_idx
    ON nba_collection_observations (observed_at);
CREATE INDEX IF NOT EXISTS nba_collection_observations_kind_idx
    ON nba_collection_observations (kind);
CREATE INDEX IF NOT EXISTS nba_collection_observations_model_idx
    ON nba_collection_observations (model_version)
    WHERE model_version IS NOT NULL;

CREATE TABLE IF NOT EXISTS nba_collection_runs (
    run_id TEXT PRIMARY KEY,
    observed_at TIMESTAMPTZ NOT NULL,
    endpoint TEXT NOT NULL,
    requests_made INTEGER NOT NULL CHECK (requests_made >= 0),
    http_status INTEGER,
    credits_last INTEGER,
    credits_used INTEGER,
    credits_remaining INTEGER,
    events_returned INTEGER NOT NULL CHECK (events_returned >= 0),
    books_seen JSONB NOT NULL,
    events_with_both_sides INTEGER NOT NULL CHECK (events_with_both_sides >= 0),
    events_with_bookmaker_timestamp INTEGER NOT NULL CHECK (events_with_bookmaker_timestamp >= 0),
    historical_endpoint_called BOOLEAN NOT NULL,
    mode TEXT NOT NULL,
    skip_reason TEXT,
    payload JSONB NOT NULL,
    CONSTRAINT nba_collection_runs_object_chk CHECK (jsonb_typeof(payload) = 'object'),
    CONSTRAINT nba_collection_runs_id_chk CHECK (payload->>'run_id' = run_id),
    CONSTRAINT nba_collection_runs_books_chk CHECK (jsonb_typeof(books_seen) = 'array')
);

CREATE INDEX IF NOT EXISTS nba_collection_runs_observed_idx
    ON nba_collection_runs (observed_at);
CREATE INDEX IF NOT EXISTS nba_collection_runs_mode_idx
    ON nba_collection_runs (mode);

CREATE TABLE IF NOT EXISTS nba_collection_conflicts (
    id TEXT PRIMARY KEY,
    record_kind TEXT NOT NULL CHECK (record_kind IN ('observation', 'run')),
    record_id TEXT NOT NULL,
    incoming_payload JSONB NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT nba_collection_conflicts_object_chk CHECK (jsonb_typeof(incoming_payload) = 'object'),
    CONSTRAINT nba_collection_conflicts_once UNIQUE (record_kind, record_id, incoming_payload)
);

CREATE INDEX IF NOT EXISTS nba_collection_conflicts_record_idx
    ON nba_collection_conflicts (record_kind, record_id);

CREATE OR REPLACE FUNCTION public.nba_collection_insert_observation(payload jsonb)
RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $nba$
DECLARE
    identity text;
    stored jsonb;
    caught_state text;
    caught_message text;
    attempts integer := 0;
BEGIN
    -- Attempt the insert before reading. A concurrent insert of the same id
    -- raises unique_violation only after the winner commits. This function
    -- then locks that row. It returns only after the incoming payload is the
    -- stored row, or a row in public.nba_collection_conflicts. If the winner
    -- disappeared, the loop inserts again instead of dropping the payload.
    identity := public.nba_collection_text(payload, 'observation_id', TRUE);
    LOOP
        attempts := attempts + 1;
        IF attempts > 5 THEN
            RAISE EXCEPTION 'nba collection observation insert was not resolved'
                USING ERRCODE = '40001';
        END IF;
        BEGIN
            INSERT INTO public.nba_collection_observations (
                observation_id,
                official_game_id,
                league_date,
                home_id,
                away_id,
                tipoff,
                kind,
                market_type,
                status,
                "window",
                comparable,
                observed_at,
                model_version,
                home_probability,
                away_probability,
                predicted_at,
                bookmaker,
                home_american,
                away_american,
                home_no_vig,
                away_no_vig,
                best_home_american,
                best_away_american,
                provider_retrieved_at,
                bookmaker_updated_at,
                ticker,
                yes_team_id,
                yes_bid,
                no_bid,
                yes_ask,
                no_ask,
                yes_ask_size,
                no_ask_size,
                last_trade_yes,
                last_trade_at,
                home_score,
                away_score,
                reconciled_at,
                detail,
                payload
            ) VALUES (
                identity,
                public.nba_collection_text(payload, 'official_game_id', TRUE),
                public.nba_collection_text(payload, 'league_date', TRUE),
                public.nba_collection_text(payload, 'home_id', TRUE),
                public.nba_collection_text(payload, 'away_id', TRUE),
                public.nba_collection_time(payload, 'tipoff', TRUE),
                public.nba_collection_text(payload, 'kind', TRUE),
                public.nba_collection_text(payload, 'market_type', TRUE),
                public.nba_collection_text(payload, 'status', TRUE),
                public.nba_collection_text(payload, 'window', TRUE),
                public.nba_collection_boolean(payload, 'comparable'),
                public.nba_collection_time(payload, 'observed_at', TRUE),
                public.nba_collection_text(payload, 'model_version', FALSE),
                public.nba_collection_text(payload, 'home_probability', FALSE),
                public.nba_collection_text(payload, 'away_probability', FALSE),
                public.nba_collection_time(payload, 'predicted_at', FALSE),
                public.nba_collection_text(payload, 'bookmaker', FALSE),
                public.nba_collection_integer(payload, 'home_american', FALSE),
                public.nba_collection_integer(payload, 'away_american', FALSE),
                public.nba_collection_text(payload, 'home_no_vig', FALSE),
                public.nba_collection_text(payload, 'away_no_vig', FALSE),
                public.nba_collection_integer(payload, 'best_home_american', FALSE),
                public.nba_collection_integer(payload, 'best_away_american', FALSE),
                public.nba_collection_time(payload, 'provider_retrieved_at', FALSE),
                public.nba_collection_time(payload, 'bookmaker_updated_at', FALSE),
                public.nba_collection_text(payload, 'ticker', FALSE),
                public.nba_collection_text(payload, 'yes_team_id', FALSE),
                public.nba_collection_text(payload, 'yes_bid', FALSE),
                public.nba_collection_text(payload, 'no_bid', FALSE),
                public.nba_collection_text(payload, 'yes_ask', FALSE),
                public.nba_collection_text(payload, 'no_ask', FALSE),
                public.nba_collection_text(payload, 'yes_ask_size', FALSE),
                public.nba_collection_text(payload, 'no_ask_size', FALSE),
                public.nba_collection_text(payload, 'last_trade_yes', FALSE),
                public.nba_collection_time(payload, 'last_trade_at', FALSE),
                public.nba_collection_integer(payload, 'home_score', FALSE),
                public.nba_collection_integer(payload, 'away_score', FALSE),
                public.nba_collection_time(payload, 'reconciled_at', FALSE),
                public.nba_collection_detail(payload),
                payload
            );
            RETURN 'persisted';
        EXCEPTION
            WHEN unique_violation OR check_violation OR not_null_violation OR data_exception THEN
                GET STACKED DIAGNOSTICS
                    caught_state = RETURNED_SQLSTATE,
                    caught_message = MESSAGE_TEXT;
        END;
        SELECT existing.payload
        INTO stored
        FROM public.nba_collection_observations AS existing
        WHERE existing.observation_id = identity
        FOR UPDATE;
        IF NOT FOUND THEN
            IF caught_state = '23505' THEN
                CONTINUE;
            END IF;
            RAISE EXCEPTION '%', caught_message USING ERRCODE = caught_state;
        END IF;
        IF stored = payload THEN
            RETURN 'duplicate';
        END IF;
        PERFORM public.nba_collection_store_conflict('observation', identity, payload);
        RETURN 'conflict';
    END LOOP;
END;
$nba$;

CREATE OR REPLACE FUNCTION public.nba_collection_insert_run(payload jsonb)
RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $nba$
DECLARE
    identity text;
    stored jsonb;
    caught_state text;
    caught_message text;
    attempts integer := 0;
BEGIN
    identity := public.nba_collection_text(payload, 'run_id', TRUE);
    LOOP
        attempts := attempts + 1;
        IF attempts > 5 THEN
            RAISE EXCEPTION 'nba collection run insert was not resolved'
                USING ERRCODE = '40001';
        END IF;
        BEGIN
            INSERT INTO public.nba_collection_runs (
                run_id,
                observed_at,
                endpoint,
                requests_made,
                http_status,
                credits_last,
                credits_used,
                credits_remaining,
                events_returned,
                books_seen,
                events_with_both_sides,
                events_with_bookmaker_timestamp,
                historical_endpoint_called,
                mode,
                skip_reason,
                payload
            ) VALUES (
                identity,
                public.nba_collection_time(payload, 'observed_at', TRUE),
                public.nba_collection_text(payload, 'endpoint', TRUE),
                public.nba_collection_integer(payload, 'requests_made', TRUE),
                public.nba_collection_integer(payload, 'http_status', FALSE),
                public.nba_collection_integer(payload, 'credits_last', FALSE),
                public.nba_collection_integer(payload, 'credits_used', FALSE),
                public.nba_collection_integer(payload, 'credits_remaining', FALSE),
                public.nba_collection_integer(payload, 'events_returned', TRUE),
                public.nba_collection_text_array(payload, 'books_seen'),
                public.nba_collection_integer(payload, 'events_with_both_sides', TRUE),
                public.nba_collection_integer(payload, 'events_with_bookmaker_timestamp', TRUE),
                public.nba_collection_boolean(payload, 'historical_endpoint_called'),
                public.nba_collection_text(payload, 'mode', TRUE),
                public.nba_collection_text(payload, 'skip_reason', FALSE),
                payload
            );
            RETURN 'persisted';
        EXCEPTION
            WHEN unique_violation OR check_violation OR not_null_violation OR data_exception THEN
                GET STACKED DIAGNOSTICS
                    caught_state = RETURNED_SQLSTATE,
                    caught_message = MESSAGE_TEXT;
        END;
        SELECT existing.payload
        INTO stored
        FROM public.nba_collection_runs AS existing
        WHERE existing.run_id = identity
        FOR UPDATE;
        IF NOT FOUND THEN
            IF caught_state = '23505' THEN
                CONTINUE;
            END IF;
            RAISE EXCEPTION '%', caught_message USING ERRCODE = caught_state;
        END IF;
        IF stored = payload THEN
            RETURN 'duplicate';
        END IF;
        PERFORM public.nba_collection_store_conflict('run', identity, payload);
        RETURN 'conflict';
    END LOOP;
END;
$nba$;

DROP TRIGGER IF EXISTS nba_collection_observations_no_update ON public.nba_collection_observations;
CREATE TRIGGER nba_collection_observations_no_update
    BEFORE UPDATE OR DELETE ON public.nba_collection_observations
    FOR EACH ROW EXECUTE FUNCTION public.nba_collection_reject_mutation();
DROP TRIGGER IF EXISTS nba_collection_observations_no_truncate ON public.nba_collection_observations;
CREATE TRIGGER nba_collection_observations_no_truncate
    BEFORE TRUNCATE ON public.nba_collection_observations
    FOR EACH STATEMENT EXECUTE FUNCTION public.nba_collection_reject_mutation();

DROP TRIGGER IF EXISTS nba_collection_runs_no_update ON public.nba_collection_runs;
CREATE TRIGGER nba_collection_runs_no_update
    BEFORE UPDATE OR DELETE ON public.nba_collection_runs
    FOR EACH ROW EXECUTE FUNCTION public.nba_collection_reject_mutation();
DROP TRIGGER IF EXISTS nba_collection_runs_no_truncate ON public.nba_collection_runs;
CREATE TRIGGER nba_collection_runs_no_truncate
    BEFORE TRUNCATE ON public.nba_collection_runs
    FOR EACH STATEMENT EXECUTE FUNCTION public.nba_collection_reject_mutation();

DROP TRIGGER IF EXISTS nba_collection_conflicts_no_update ON public.nba_collection_conflicts;
CREATE TRIGGER nba_collection_conflicts_no_update
    BEFORE UPDATE OR DELETE ON public.nba_collection_conflicts
    FOR EACH ROW EXECUTE FUNCTION public.nba_collection_reject_mutation();
DROP TRIGGER IF EXISTS nba_collection_conflicts_no_truncate ON public.nba_collection_conflicts;
CREATE TRIGGER nba_collection_conflicts_no_truncate
    BEFORE TRUNCATE ON public.nba_collection_conflicts
    FOR EACH STATEMENT EXECUTE FUNCTION public.nba_collection_reject_mutation();

ALTER TABLE nba_collection_observations ENABLE ROW LEVEL SECURITY;
ALTER TABLE nba_collection_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE nba_collection_conflicts ENABLE ROW LEVEL SECURITY;

DO $nba$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
        OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
        OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        RAISE EXCEPTION 'roles anon, authenticated, and service_role are required';
    END IF;
END;
$nba$;

REVOKE ALL ON TABLE nba_collection_observations FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE nba_collection_runs FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON TABLE nba_collection_conflicts FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE nba_collection_observations, nba_collection_runs, nba_collection_conflicts TO service_role;

REVOKE ALL ON FUNCTION public.nba_collection_text(jsonb, text, boolean) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_integer(jsonb, text, boolean) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_boolean(jsonb, text) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_time(jsonb, text, boolean) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_text_array(jsonb, text) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_detail(jsonb) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_reject_mutation() FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_store_conflict(text, text, jsonb) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_insert_observation(jsonb) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.nba_collection_insert_run(jsonb) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION nba_collection_insert_observation(jsonb), nba_collection_insert_run(jsonb) TO service_role;

-- The security-definer insert runs as the migration role and calls the
-- helpers. Revoking PUBLIC also removes that role's inherited execute grant.
DO $nba$
DECLARE
    fn regprocedure;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        'nba_collection_text(jsonb,text,boolean)'::regprocedure,
        'nba_collection_integer(jsonb,text,boolean)'::regprocedure,
        'nba_collection_boolean(jsonb,text)'::regprocedure,
        'nba_collection_time(jsonb,text,boolean)'::regprocedure,
        'nba_collection_text_array(jsonb,text)'::regprocedure,
        'public.nba_collection_detail(jsonb)'::regprocedure,
        'public.nba_collection_reject_mutation()'::regprocedure,
        'public.nba_collection_store_conflict(text,text,jsonb)'::regprocedure,
        'public.nba_collection_insert_observation(jsonb)'::regprocedure,
        'public.nba_collection_insert_run(jsonb)'::regprocedure
    ]
    LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I', fn, current_user);
    END LOOP;
END;
$nba$;
