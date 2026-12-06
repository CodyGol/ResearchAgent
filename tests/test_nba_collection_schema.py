"""Schema contract for the unapplied NBA collection migration."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from services.nba.prospective import CollectionRun, ProspectiveObservation

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "007_nba_collection_log.sql"
NFL_QUOTES = ROOT / "db" / "migrations" / "002_sports_quotes.sql"
OBSERVATION_LOG = ROOT / "tests" / "fixtures" / "nba" / "observations_snapshot.jsonl"
RUN_LOG = ROOT / "tests" / "fixtures" / "nba" / "runs_snapshot.jsonl"
CONTAINER = "nba-collection-schema-test"
# The official postgres image first runs a temporary server that listens on its unix socket only, stops it, and then
# starts the real server. A socket probe can pass against the temporary server, which is gone by the next command
# ("connection to server on socket /run/postgresql/.s.PGSQL.5432 failed"). Only the real server listens on TCP, so
# every client call inside the container connects to loopback on an explicit port. That is the same on macOS and
# Linux hosts, because the commands run inside the container rather than on the host.
PGHOST = "127.0.0.1"
PGPORT = "5432"
PSQL_CONNECTION = ["-h", PGHOST, "-p", PGPORT, "-U", "postgres"]
SAFE_SEARCH_PATH = "pg_catalog, public, pg_temp"

DECIMAL_FIELDS = (
    "home_probability",
    "away_probability",
    "home_no_vig",
    "away_no_vig",
    "yes_bid",
    "no_bid",
    "yes_ask",
    "no_ask",
    "yes_ask_size",
    "no_ask_size",
    "last_trade_yes",
)
INTEGER_FIELDS = (
    "home_american",
    "away_american",
    "best_home_american",
    "best_away_american",
    "home_score",
    "away_score",
)
TIMESTAMP_FIELDS = (
    "tipoff",
    "observed_at",
    "predicted_at",
    "provider_retrieved_at",
    "bookmaker_updated_at",
    "last_trade_at",
    "reconciled_at",
)


def test_migration_matches_serialized_models_and_locks_writes() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    observation_columns = _columns(sql, "nba_collection_observations")
    run_columns = _columns(sql, "nba_collection_runs")
    assert set(ProspectiveObservation.model_fields) <= set(observation_columns)
    assert set(observation_columns) - set(ProspectiveObservation.model_fields) == {"payload"}
    assert set(CollectionRun.model_fields) <= set(run_columns)
    assert set(run_columns) - set(CollectionRun.model_fields) == {"payload"}
    for name in DECIMAL_FIELDS:
        assert f"{name} TEXT" in sql
    for name in INTEGER_FIELDS:
        assert f"{name} INTEGER" in sql
    for name in TIMESTAMP_FIELDS:
        assert f"{name} TIMESTAMPTZ" in sql
    assert "NUMERIC" not in sql
    assert "DOUBLE PRECISION" not in sql
    assert "CREATE POLICY" not in sql
    assert "ALTER TABLE sports_" not in sql
    assert "ALTER TABLE research_" not in sql
    assert "nba_collection_reject_mutation" in sql
    assert "nba_collection_insert_observation" in sql
    assert "nba_collection_insert_run" in sql
    assert "nba_collection_conflicts" in sql
    for table in ("nba_collection_observations", "nba_collection_runs", "nba_collection_conflicts"):
        assert f"REVOKE ALL ON TABLE {table} FROM PUBLIC, anon, authenticated, service_role;" in sql
        assert f"BEFORE UPDATE OR DELETE ON public.{table}" in sql
    assert "GRANT SELECT ON TABLE nba_collection_observations, nba_collection_runs, nba_collection_conflicts TO service_role;" in sql
    assert "GRANT EXECUTE ON FUNCTION nba_collection_insert_observation(jsonb), nba_collection_insert_run(jsonb) TO service_role;" in sql
    assert f"SET search_path = {SAFE_SEARCH_PATH}" in sql
    assert "SET search_path = public\n" not in sql
    assert "INSERT INTO public.nba_collection_observations (" in sql
    assert "INSERT INTO public.nba_collection_runs (" in sql
    assert "INSERT INTO public.nba_collection_conflicts (" in sql
    assert "FROM public.nba_collection_observations AS existing" in sql
    assert "FROM public.nba_collection_runs AS existing" in sql
    assert "FOR UPDATE;" in sql
    assert "PERFORM public.nba_collection_store_conflict(" in sql
    assert (
        "REVOKE ALL ON FUNCTION public.nba_collection_store_conflict(text, text, jsonb) "
        "FROM PUBLIC, anon, authenticated, service_role;"
    ) in sql
    nfl = NFL_QUOTES.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS sports_quote_observations" in nfl
    assert "nba_collection" not in nfl


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker is required to apply the migration locally")
def test_throwaway_postgres_enforces_append_only_roles() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    subprocess.run(["docker", "rm", "-f", CONTAINER], check=False, capture_output=True)
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER,
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=trust",
            "postgres:16-alpine",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"postgres container did not start: {started.stderr.strip()}")
    try:
        _wait_until_ready()
        _psql(
            """
            CREATE ROLE anon NOLOGIN;
            CREATE ROLE authenticated NOLOGIN;
            CREATE ROLE service_role NOLOGIN BYPASSRLS;
            CREATE TABLE sports_events (id text PRIMARY KEY, note text);
            INSERT INTO sports_events VALUES ('nfl-sentinel', 'keep');
            CREATE TABLE research_runs (id integer PRIMARY KEY);
            INSERT INTO research_runs VALUES (1);
            """
        )
        _psql(sql)
        _psql(sql)
        assert _select("SELECT note FROM sports_events WHERE id = 'nfl-sentinel';") == "keep"
        assert _select("SELECT count(*) FROM research_runs;") == "1"
        observation = _observation()
        encoded = json.dumps(observation)
        assert _select(f"SELECT nba_collection_insert_observation({_literal(encoded)}::jsonb);") == "persisted"
        assert _select(f"SELECT nba_collection_insert_observation({_literal(encoded)}::jsonb);") == "duplicate"
        assert _select("SELECT count(*) FROM nba_collection_observations;") == "1"
        assert _select("SELECT yes_ask FROM nba_collection_observations;") == "0.7900"
        assert _select("SELECT jsonb_typeof(payload->'yes_ask') FROM nba_collection_observations;") == "string"
        assert _select("SELECT payload->>'tipoff' FROM nba_collection_observations;") == "2026-12-04T03:00:00Z"
        changed = dict(observation, yes_ask="0.8000")
        changed_sql = _literal(json.dumps(changed))
        assert _select(f"SELECT nba_collection_insert_observation({changed_sql}::jsonb);") == "conflict"
        assert _select(f"SELECT nba_collection_insert_observation({changed_sql}::jsonb);") == "conflict"
        assert _select("SELECT count(*) FROM nba_collection_observations;") == "1"
        assert _select("SELECT yes_ask FROM nba_collection_observations;") == "0.7900"
        assert _select("SELECT count(*) FROM nba_collection_conflicts;") == "1"
        assert _select("SELECT incoming_payload->>'yes_ask' FROM nba_collection_conflicts;") == "0.8000"
        run = _run()
        assert _select(f"SELECT nba_collection_insert_run({_literal(json.dumps(run))}::jsonb);") == "persisted"
        assert _select(f"SELECT nba_collection_insert_run({_literal(json.dumps(run))}::jsonb);") == "duplicate"
        refused = _psql("UPDATE nba_collection_observations SET kind = 'changed';", check=False)
        assert refused.returncode != 0
        assert "append-only" in refused.stderr
        assert _select("SELECT kind FROM nba_collection_observations;") == "kalshi"
        deleted = _psql("DELETE FROM nba_collection_observations;", check=False)
        assert deleted.returncode != 0
        assert "append-only" in deleted.stderr
        truncated = _psql("TRUNCATE nba_collection_observations;", check=False)
        assert truncated.returncode != 0
        service_update = _psql(
            "SET ROLE service_role; UPDATE nba_collection_observations SET kind = 'changed';",
            check=False,
        )
        assert service_update.returncode != 0
        assert "permission denied" in service_update.stderr
        service_insert = _psql(
            "SET ROLE service_role; INSERT INTO nba_collection_runs (run_id, observed_at, endpoint, requests_made, events_returned, books_seen, events_with_both_sides, events_with_bookmaker_timestamp, historical_endpoint_called, mode, payload) VALUES ('x', now(), 'https://example.test', 0, 0, '[]', 0, 0, false, 'window', '{}');",
            check=False,
        )
        assert service_insert.returncode != 0
        assert "permission denied" in service_insert.stderr
        for role in ("anon", "authenticated"):
            denied = _psql(f"SET ROLE {role}; SELECT count(*) FROM nba_collection_observations;", check=False)
            assert denied.returncode != 0
            assert "permission denied" in denied.stderr
        service_read = _psql(
            "SET ROLE service_role; SELECT count(*) FROM nba_collection_observations;",
            check=False,
        )
        assert service_read.returncode == 0
        assert "1" in service_read.stdout
        number = dict(observation, observation_id="obs-number", yes_ask=0.79)
        rejected = _psql(
            f"SELECT nba_collection_insert_observation({_literal(json.dumps(number))}::jsonb);",
            check=False,
        )
        assert rejected.returncode != 0
        assert _select("SELECT count(*) FROM nba_collection_observations;") == "1"
        _assert_security_definer_cannot_be_shadowed(observation, run)
        _assert_concurrent_observation_writes(observation)
        _assert_direct_writes_and_role_execute_are_denied(observation)
        _assert_raw_jsonl_replay_is_idempotent()
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], check=False, capture_output=True)


def _columns(sql: str, table: str) -> list[str]:
    start = sql.index(f"CREATE TABLE IF NOT EXISTS {table} (")
    body = sql[start:].split(");", 1)[0]
    names: list[str] = []
    in_constraint = False
    for line in body.splitlines()[1:]:
        stripped = line.strip().rstrip(",")
        if not stripped:
            continue
        if in_constraint:
            if stripped == ")":
                in_constraint = False
            continue
        if stripped.startswith("CONSTRAINT"):
            in_constraint = True
            continue
        names.append(stripped.split()[0].strip('"'))
    return names


def _observation() -> dict[str, object]:
    return {
        "observation_id": "obs-1",
        "official_game_id": "0022600340",
        "league_date": "2026-12-03",
        "home_id": "por",
        "away_id": "uta",
        "tipoff": "2026-12-04T03:00:00Z",
        "kind": "kalshi",
        "market_type": "h2h",
        "status": "valid",
        "window": "inside",
        "comparable": False,
        "observed_at": "2026-12-04T02:44:50Z",
        "model_version": "nba-elo-v1",
        "home_probability": "0.88358307",
        "away_probability": "0.11641693",
        "predicted_at": "2026-12-04T02:44:50Z",
        "bookmaker": None,
        "home_american": None,
        "away_american": None,
        "home_no_vig": None,
        "away_no_vig": None,
        "best_home_american": None,
        "best_away_american": None,
        "provider_retrieved_at": None,
        "bookmaker_updated_at": None,
        "ticker": "KXNBAGAME-26DEC03UTAPOR-POR",
        "yes_team_id": "por",
        "yes_bid": "0.7800",
        "no_bid": "0.2100",
        "yes_ask": "0.7900",
        "no_ask": "0.2200",
        "yes_ask_size": "211181.31",
        "no_ask_size": "494954.80",
        "last_trade_yes": "0.7900",
        "last_trade_at": "2026-12-04T02:44:40Z",
        "home_score": None,
        "away_score": None,
        "reconciled_at": None,
        "detail": "",
    }


def _run() -> dict[str, object]:
    return {
        "run_id": "run-1",
        "observed_at": "2026-12-04T02:44:50Z",
        "endpoint": "https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
        "requests_made": 0,
        "http_status": None,
        "credits_last": None,
        "credits_used": None,
        "credits_remaining": 498,
        "events_returned": 0,
        "books_seen": [],
        "events_with_both_sides": 0,
        "events_with_bookmaker_timestamp": 0,
        "historical_endpoint_called": False,
        "mode": "before_window",
        "skip_reason": "before_window",
    }


def _literal(value: str) -> str:
    return "$json$" + value + "$json$"


def _wait_until_ready() -> None:
    for _ in range(50):
        ready = subprocess.run(
            ["docker", "exec", CONTAINER, "pg_isready", *PSQL_CONNECTION],
            check=False,
            capture_output=True,
            text=True,
        )
        if ready.returncode == 0:
            probe = subprocess.run(
                ["docker", "exec", CONTAINER, "psql", *PSQL_CONNECTION, "-q", "-c", "SELECT 1"],
                check=False,
                capture_output=True,
                text=True,
            )
            if probe.returncode == 0:
                return
        time.sleep(0.3)
    pytest.fail("throwaway postgres did not become ready")


def _assert_security_definer_cannot_be_shadowed(observation: dict[str, object], run: dict[str, object]) -> None:
    config = _select(
        """
        SELECT coalesce(jsonb_object_agg(proname, proconfig), '{}'::jsonb)::text
        FROM pg_proc
        WHERE proname LIKE 'nba_collection%';
        """
    )
    search_paths = json.loads(config)
    assert search_paths
    for name, setting in search_paths.items():
        assert setting == [f"search_path={SAFE_SEARCH_PATH}"], name
    definers = _select(
        """
        SELECT coalesce(jsonb_agg(proname ORDER BY proname), '[]'::jsonb)::text
        FROM pg_proc
        WHERE proname LIKE 'nba_collection%' AND prosecdef;
        """
    )
    assert json.loads(definers) == [
        "nba_collection_insert_observation",
        "nba_collection_insert_run",
    ]
    shadowed_observation = dict(observation, observation_id="shadow-obs", detail="landed-in-public")
    changed_observation = dict(shadowed_observation, detail="conflict-in-public")
    shadowed_run = dict(run, run_id="shadow-run")
    script = f"""
    SET ROLE service_role;
    SET search_path TO pg_temp, public;
    CREATE TEMP TABLE nba_collection_observations
        (LIKE public.nba_collection_observations INCLUDING DEFAULTS);
    CREATE TEMP TABLE nba_collection_runs
        (LIKE public.nba_collection_runs INCLUDING DEFAULTS);
    CREATE TEMP TABLE nba_collection_conflicts
        (LIKE public.nba_collection_conflicts INCLUDING DEFAULTS);
    CREATE FUNCTION pg_temp.nba_collection_text(payload jsonb, key text, required boolean)
    RETURNS text
    LANGUAGE plpgsql
    AS $fn$
    BEGIN
        RAISE EXCEPTION 'shadow helper';
    END;
    $fn$;
    DO $shadow$
    DECLARE
        status text;
    BEGIN
        status := public.nba_collection_insert_observation({_literal(json.dumps(shadowed_observation))}::jsonb);
        IF status <> 'persisted' THEN
            RAISE EXCEPTION 'shadow observation returned %', status;
        END IF;
        status := public.nba_collection_insert_observation({_literal(json.dumps(changed_observation))}::jsonb);
        IF status <> 'conflict' THEN
            RAISE EXCEPTION 'shadow conflict returned %', status;
        END IF;
        status := public.nba_collection_insert_run({_literal(json.dumps(shadowed_run))}::jsonb);
        IF status <> 'persisted' THEN
            RAISE EXCEPTION 'shadow run returned %', status;
        END IF;
    END;
    $shadow$;
    SELECT temp_observations.count || '|' || public_observations.count || '|'
        || temp_conflicts.count || '|' || public_conflicts.count || '|'
        || temp_runs.count || '|' || public_runs.count
    FROM (SELECT count(*) FROM pg_temp.nba_collection_observations) AS temp_observations,
         (SELECT count(*) FROM public.nba_collection_observations WHERE observation_id = 'shadow-obs') AS public_observations,
         (SELECT count(*) FROM pg_temp.nba_collection_conflicts) AS temp_conflicts,
         (SELECT count(*) FROM public.nba_collection_conflicts WHERE record_id = 'shadow-obs') AS public_conflicts,
         (SELECT count(*) FROM pg_temp.nba_collection_runs) AS temp_runs,
         (SELECT count(*) FROM public.nba_collection_runs WHERE run_id = 'shadow-run') AS public_runs;
    """
    assert _select(script) == "0|1|0|1|0|1"
    assert _select("SELECT payload->>'detail' FROM public.nba_collection_observations WHERE observation_id = 'shadow-obs';") == "landed-in-public"
    assert _select("SELECT incoming_payload->>'detail' FROM public.nba_collection_conflicts WHERE record_id = 'shadow-obs';") == "conflict-in-public"


def _assert_concurrent_observation_writes(observation: dict[str, object]) -> None:
    variants = []
    for index in range(16):
        body = dict(observation, observation_id="race-conflict", detail=f"variant-{index}")
        variants.append(json.dumps(body))
    conflict_results = _parallel(
        [f"SELECT public.nba_collection_insert_observation({_literal(body)}::jsonb);" for body in variants]
    )
    _assert_no_unique_violation(conflict_results)
    statuses = [_status(result) for result in conflict_results]
    assert statuses.count("persisted") == 1
    assert statuses.count("conflict") == 15
    assert _select("SELECT count(*) FROM public.nba_collection_observations WHERE observation_id = 'race-conflict';") == "1"
    winner = _select("SELECT payload->>'detail' FROM public.nba_collection_observations WHERE observation_id = 'race-conflict';")
    retained = _select(
        """
        SELECT coalesce(string_agg(incoming_payload->>'detail', ',' ORDER BY incoming_payload->>'detail'), '')
        FROM public.nba_collection_conflicts
        WHERE record_id = 'race-conflict';
        """
    ).split(",")
    assert set(retained) | {winner} == {f"variant-{index}" for index in range(16)}
    assert len(retained) == 15
    repeated = next(body for body in variants if json.loads(body)["detail"] != winner)
    assert _select(f"SELECT public.nba_collection_insert_observation({_literal(repeated)}::jsonb);") == "conflict"
    assert _select("SELECT count(*) FROM public.nba_collection_conflicts WHERE record_id = 'race-conflict';") == "15"

    identical = json.dumps(dict(observation, observation_id="race-same", detail="machine_unavailable"))
    identical_results = _parallel(
        [f"SELECT public.nba_collection_insert_observation({_literal(identical)}::jsonb);" for _ in range(16)]
    )
    _assert_no_unique_violation(identical_results)
    identical_statuses = [_status(result) for result in identical_results]
    assert identical_statuses.count("persisted") == 1
    assert identical_statuses.count("duplicate") == 15
    assert _select("SELECT count(*) FROM public.nba_collection_observations WHERE observation_id = 'race-same';") == "1"
    assert _select("SELECT count(*) FROM public.nba_collection_conflicts WHERE record_id = 'race-same';") == "0"

    run_variants = []
    for index in range(16):
        body = dict(_run(), run_id="race-run", skip_reason=f"run-variant-{index}")
        run_variants.append(json.dumps(body))
    run_results = _parallel(
        [f"SELECT public.nba_collection_insert_run({_literal(body)}::jsonb);" for body in run_variants]
    )
    _assert_no_unique_violation(run_results)
    run_statuses = [_status(result) for result in run_results]
    assert run_statuses.count("persisted") == 1
    assert run_statuses.count("conflict") == 15
    assert _select("SELECT count(*) FROM public.nba_collection_conflicts WHERE record_id = 'race-run';") == "15"


def _assert_direct_writes_and_role_execute_are_denied(observation: dict[str, object]) -> None:
    encoded = _literal(json.dumps(observation))
    updates = {
        "nba_collection_observations": "UPDATE nba_collection_observations SET kind = kind;",
        "nba_collection_runs": "UPDATE nba_collection_runs SET mode = mode;",
        "nba_collection_conflicts": "UPDATE nba_collection_conflicts SET record_kind = record_kind;",
    }
    for table, update in updates.items():
        for statement in (
            f"INSERT INTO {table} DEFAULT VALUES;",
            update,
            f"DELETE FROM {table};",
            f"TRUNCATE {table};",
        ):
            denied = _psql(f"SET ROLE service_role; {statement}", check=False)
            assert denied.returncode != 0, statement
            assert "permission denied" in denied.stderr, denied.stderr
    for role in ("anon", "authenticated"):
        for statement in (
            "SELECT count(*) FROM nba_collection_observations;",
            "SELECT count(*) FROM nba_collection_runs;",
            "SELECT count(*) FROM nba_collection_conflicts;",
            f"SELECT public.nba_collection_insert_observation({encoded}::jsonb);",
            f"SELECT public.nba_collection_insert_run({encoded}::jsonb);",
        ):
            denied = _psql(f"SET ROLE {role}; {statement}", check=False)
            assert denied.returncode != 0, (role, statement, denied.stderr)
            assert "permission denied" in denied.stderr
    helper = _psql(
        "SET ROLE service_role; SELECT public.nba_collection_store_conflict('observation', 'x', '{}'::jsonb);",
        check=False,
    )
    assert helper.returncode != 0
    assert "permission denied" in helper.stderr


def _assert_raw_jsonl_replay_is_idempotent() -> None:
    observations = _json_lines(OBSERVATION_LOG)
    runs = _json_lines(RUN_LOG)
    before = _log_counts()
    _replay("public.nba_collection_insert_observation", observations)
    _replay("public.nba_collection_insert_run", runs)
    after = _log_counts()
    assert after["observations"] - before["observations"] == len(observations)
    assert after["runs"] - before["runs"] == len(runs)
    assert after["conflicts"] == before["conflicts"]
    _assert_payloads_match_source("nba_collection_observations", "observation_id", observations)
    _assert_payloads_match_source("nba_collection_runs", "run_id", runs)
    _assert_source_semantics(observations, runs, before, after)
    second_conflicts = after["conflicts"]
    _replay("public.nba_collection_insert_observation", observations)
    _replay("public.nba_collection_insert_run", runs)
    third = _log_counts()
    assert third["observations"] == after["observations"]
    assert third["runs"] == after["runs"]
    assert third["conflicts"] == second_conflicts
    _assert_source_semantics(observations, runs, before, third)


def _assert_payloads_match_source(table: str, id_column: str, lines: list[str]) -> None:
    stored = json.loads(
        _select(
            f"""
            SELECT coalesce(jsonb_object_agg({id_column}, payload), '{{}}'::jsonb)::text
            FROM public.{table};
            """
        )
    )
    seen: set[str] = set()
    for line in lines:
        body = json.loads(line)
        identity = body[id_column]
        assert identity not in seen, identity
        seen.add(identity)
        assert stored[identity] == body


def _assert_source_semantics(
    observations: list[str],
    runs: list[str],
    before: dict[str, int],
    after: dict[str, int],
) -> None:
    observation_bodies = [json.loads(line) for line in observations]
    run_bodies = [json.loads(line) for line in runs]
    assert after["ask_07900"] - before["ask_07900"] == sum(body.get("yes_ask") == "0.7900" for body in observation_bodies)
    assert after["elo"] - before["elo"] == sum(body.get("home_probability") == "0.88358307" for body in observation_bodies)
    assert after["detail_absent"] - before["detail_absent"] == sum("detail" not in body for body in observation_bodies)
    assert after["reconciled_absent"] - before["reconciled_absent"] == sum(
        "reconciled_at" not in body for body in observation_bodies
    )
    assert after["score_absent"] - before["score_absent"] == sum("home_score" not in body for body in observation_bodies)
    assert after["null_probability"] - before["null_probability"] == sum(
        "home_probability" in body and body["home_probability"] is None for body in observation_bodies
    )
    assert after["tipoff_z"] - before["tipoff_z"] == sum(
        isinstance(body.get("tipoff"), str) and body["tipoff"].endswith("Z") for body in observation_bodies
    )
    assert after["skip_absent"] - before["skip_absent"] == sum("skip_reason" not in body for body in run_bodies)


def _log_counts() -> dict[str, int]:
    row = _select(
        """
        SELECT observations.count || '|' || runs.count || '|' || conflicts.count || '|'
            || asks.count || '|' || elo.count || '|' || detail_absent.count || '|'
            || reconciled_absent.count || '|' || score_absent.count || '|'
            || null_probability.count || '|' || tipoff_z.count || '|' || skip_absent.count
        FROM (SELECT count(*) FROM public.nba_collection_observations) AS observations,
             (SELECT count(*) FROM public.nba_collection_runs) AS runs,
             (SELECT count(*) FROM public.nba_collection_conflicts) AS conflicts,
             (SELECT count(*) FROM public.nba_collection_observations
                WHERE payload->>'yes_ask' = '0.7900' AND jsonb_typeof(payload->'yes_ask') = 'string') AS asks,
             (SELECT count(*) FROM public.nba_collection_observations
                WHERE payload->>'home_probability' = '0.88358307'
                  AND jsonb_typeof(payload->'home_probability') = 'string') AS elo,
             (SELECT count(*) FROM public.nba_collection_observations WHERE NOT payload ? 'detail') AS detail_absent,
             (SELECT count(*) FROM public.nba_collection_observations WHERE NOT payload ? 'reconciled_at') AS reconciled_absent,
             (SELECT count(*) FROM public.nba_collection_observations WHERE NOT payload ? 'home_score') AS score_absent,
             (SELECT count(*) FROM public.nba_collection_observations WHERE payload->'home_probability' = 'null'::jsonb) AS null_probability,
             (SELECT count(*) FROM public.nba_collection_observations WHERE right(payload->>'tipoff', 1) = 'Z') AS tipoff_z,
             (SELECT count(*) FROM public.nba_collection_runs WHERE NOT payload ? 'skip_reason') AS skip_absent;
        """
    )
    keys = (
        "observations",
        "runs",
        "conflicts",
        "ask_07900",
        "elo",
        "detail_absent",
        "reconciled_absent",
        "score_absent",
        "null_probability",
        "tipoff_z",
        "skip_absent",
    )
    return dict(zip(keys, (int(part) for part in row.split("|")), strict=True))


def _json_lines(path: Path) -> list[str]:
    assert path.is_file(), path
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert lines
    assert all("$jsonl$" not in line for line in lines)
    return lines


def _replay(function: str, lines: list[str]) -> None:
    statements = [f"SELECT {function}({_literal(line)}::jsonb);" for line in lines]
    _psql("\n".join(statements))


def _parallel(statements: list[str]) -> list[subprocess.CompletedProcess[str]]:
    barrier = threading.Barrier(len(statements))
    results: list[subprocess.CompletedProcess[str] | None] = [None] * len(statements)

    def run_one(index: int, statement: str) -> None:
        barrier.wait()
        results[index] = _psql("\\pset tuples_only on\n" + statement, check=False)

    threads = [
        threading.Thread(target=run_one, args=(index, statement))
        for index, statement in enumerate(statements)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return [result for result in results if result is not None]


def _assert_no_unique_violation(results: list[subprocess.CompletedProcess[str]]) -> None:
    assert len(results) == 16
    for result in results:
        assert result.returncode == 0, result.stderr
        assert "duplicate key" not in result.stderr
        assert "unique" not in result.stderr.lower()


def _status(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout.strip()


def _psql(sql: str, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["docker", "exec", "-i", CONTAINER, "psql", *PSQL_CONNECTION, "-v", "ON_ERROR_STOP=1", "-q"],
        input=sql,
        text=True,
        capture_output=True,
        check=False,
    )
    if check and completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return completed


def _select(sql: str) -> str:
    completed = _psql(f"\\pset tuples_only on\n{sql}")
    return completed.stdout.strip()
