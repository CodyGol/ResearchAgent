"""Matchup Snapshot: rest math, line movement, stat and injury payloads, store, fetch, and refresh wiring.

Frozen fixtures only. ``tests/conftest.py`` points the snapshot store at an empty temp path and refuses HTTP.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.nba import game_router, matchup_store
from services.nba.game_view import ScheduleGame, build_game_view
from services.nba.matchup_compute import (
    MatchupInputs,
    RestIndex,
    build_snapshot,
    build_summary,
    line_movement,
    rest_index_for,
    slate_date,
)
from services.nba.matchup_fetch import (
    FetcherUnavailable,
    TableSpec,
    collect_matchup,
    season_label,
    table_specs,
)
from services.nba.matchup_models import InjuryPayload, MatchupSnapshot, TeamStatsPayload
from services.nba.matchup_stats import display_name, injury_payload, number, player_lookup, team_stats_payload
from services.nba.matchup_store import (
    SnapshotError,
    StoredSnapshot,
    append_local,
    latest_local,
    load_matchup_inputs,
    make_snapshot,
)
from services.nba.prospective import ProspectiveObservation
from tests.test_nba_refresh import NOW, Spy, _payload, _run

FIXTURES = Path(__file__).parent / "fixtures" / "nba" / "matchup"
TABLES = json.loads((FIXTURES / "team_tables.json").read_text())
INJURY_ROWS = json.loads((FIXTURES / "injury_rows.json").read_text())
MOMENT = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
SLATE_DAY = date(2026, 12, 6)


# --- rest and schedule fatigue ---------------------------------------------------------------------


def _game(game_id: str, tip: str, home: str, away: str, status: str = "scheduled") -> ScheduleGame:
    return ScheduleGame(
        official_game_id=game_id,
        league_date=tip[:10],
        tipoff=datetime.fromisoformat(tip.replace("Z", "+00:00")),
        home_id=home,
        away_id=away,
        status=status,
    )


def _day(day: int, hour: int = 0) -> str:
    """A tip-off in UTC on Dec ``day`` at ``hour``. Hour 0 is 7 PM Eastern on the previous day."""

    return f"2026-12-{day:02d}T{hour:02d}:00:00Z"


def test_rest_days_zero_is_back_to_back_and_first_game_is_null() -> None:
    games = [
        _game("0000000001", _day(2, 20), "por", "lal"),
        _game("0000000002", _day(3, 20), "por", "den"),
        _game("0000000003", _day(6, 20), "por", "sas"),
    ]
    index = RestIndex(games)
    first, second, third = (index.team_rest("por", game.tipoff) for game in games)
    assert first.rest_days is None and first.is_b2b is False and first.is_3_in_4 is False
    assert second.rest_days == 0 and second.is_b2b is True
    assert third.rest_days == 2 and third.is_b2b is False


def test_three_in_four_counts_this_game_and_two_earlier_in_four_calendar_days() -> None:
    games = [
        _game("0000000001", _day(1, 20), "por", "lal"),
        _game("0000000002", _day(2, 20), "uta", "por"),
        _game("0000000003", _day(4, 20), "por", "sas"),  # Dec 1, 2, 4: third game in four days
        _game("0000000004", _day(9, 20), "por", "okc"),
    ]
    index = RestIndex(games)
    third = index.team_rest("por", games[2].tipoff)
    assert third.is_3_in_4 is True and third.rest_days == 1 and third.is_b2b is False
    assert index.team_rest("por", games[1].tipoff).is_3_in_4 is False  # only two games so far
    assert index.team_rest("por", games[3].tipoff).is_3_in_4 is False  # nothing in Dec 6-8


def test_three_games_spread_over_five_days_is_not_three_in_four() -> None:
    games = [_game(f"000000000{n}", _day(day, 20), "por", "lal") for n, day in enumerate([1, 3, 5], start=1)]
    assert RestIndex(games).team_rest("por", games[2].tipoff).is_3_in_4 is False


def test_canceled_and_postponed_games_are_not_games_played() -> None:
    games = [
        _game("0000000001", _day(2, 20), "por", "lal"),
        _game("0000000002", _day(3, 20), "por", "den", status="postponed"),
        _game("0000000003", _day(4, 20), "por", "sas", status="canceled"),
        _game("0000000004", _day(5, 20), "por", "okc"),
    ]
    assert RestIndex(games).team_rest("por", games[3].tipoff).rest_days == 2


def test_slate_date_is_the_eastern_date_not_the_utc_date() -> None:
    # 10 PM ET Dec 5 and 3 PM ET Dec 6 share a UTC date.
    late = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
    afternoon = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    assert slate_date(late) == date(2026, 12, 5)
    assert slate_date(afternoon) == date(2026, 12, 6)
    games = [_game("0000000001", "2026-12-06T03:00:00Z", "por", "lal"), _game("0000000002", "2026-12-06T20:00:00Z", "por", "den")]
    assert RestIndex(games).team_rest("por", games[1].tipoff).rest_days == 0


def test_rest_edge_sign_favors_the_rested_side() -> None:
    games = [
        _game("0000000001", _day(3, 20), "por", "uta"),  # both teams played Dec 3 ...
        _game("0000000002", _day(4, 20), "uta", "lal"),  # ... then utah played again on Dec 4
        _game("0000000003", _day(6, 20), "por", "uta"),
    ]
    context = RestIndex(games).context(games[2])
    assert context.home.rest_days == 2 and context.away.rest_days == 1
    assert context.rest_edge == 1  # home - away: positive favors home
    flipped = RestIndex(games).context_for("por", "uta", games[2].tipoff)
    assert flipped.rest_edge == -1


def test_rest_edge_is_null_when_a_team_has_no_prior_game() -> None:
    games = [_game("0000000001", _day(6, 20), "por", "uta")]
    context = RestIndex(games).context(games[0])
    assert context.rest_edge is None and context.home.rest_days is None


def test_rest_index_cache_is_keyed_on_the_list_identity() -> None:
    first = [_game("0000000001", _day(6, 20), "por", "uta")]
    second = [_game("0000000001", _day(6, 20), "por", "uta")]
    assert rest_index_for(first) is rest_index_for(first)
    assert rest_index_for(second) is not rest_index_for(first)


# --- consensus line movement -----------------------------------------------------------------------


def _consensus(identity: str, minute: int, home: str | None, **fields: object) -> ProspectiveObservation:
    payload: dict[str, object] = {
        "observation_id": identity,
        "official_game_id": "0022601300",
        "league_date": "2026-12-06",
        "home_id": "atl",
        "away_id": "bos",
        "tipoff": datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc),
        "kind": "consensus",
        "market_type": "h2h",
        "status": "valid",
        "window": "inside",
        "comparable": True,
        "observed_at": datetime(2026, 12, 6, 23, minute, tzinfo=timezone.utc),
        "bookmaker": "consensus",
        "home_no_vig": home,
    }
    payload.update(fields)
    return ProspectiveObservation.model_validate(payload)


def test_line_movement_runs_first_to_latest_in_chronological_order() -> None:
    rows = [  # deliberately not in time order
        _consensus("c3", 50, "0.65000000"),
        _consensus("c1", 30, "0.61000000", window="before_window", status="outside_window", comparable=False),
        _consensus("c2", 40, "0.63000000"),
    ]
    movement = line_movement(rows)
    assert movement.observation_count == 3  # the outside_window row is a stored consensus observation
    assert movement.open_home_prob == "0.61000000"
    assert movement.current_home_prob == "0.65000000"
    assert movement.home_prob_delta == "0.04000000"
    assert movement.first_observed_at == "2026-12-06T23:30:00Z"
    assert movement.last_observed_at == "2026-12-06T23:50:00Z"


def test_line_movement_compares_an_overnight_outside_window_open_with_a_later_in_window_price() -> None:
    overnight = datetime(2026, 12, 6, 8, 22, 18, tzinfo=timezone.utc)
    rows = [
        _consensus("night", 0, "0.58000000", status="outside_window", window="before_window", comparable=False, observed_at=overnight),
        _consensus("tip", 40, "0.63000000"),  # in window, 23:40Z the same day
    ]
    movement = line_movement(rows)
    assert movement.observation_count == 2
    assert movement.open_home_prob == "0.58000000"
    assert movement.current_home_prob == "0.63000000"
    assert movement.home_prob_delta == "0.05000000"
    assert movement.first_observed_at == "2026-12-06T08:22:18Z"
    assert movement.last_observed_at == "2026-12-06T23:40:00Z"


def test_line_movement_uses_outside_window_rows_when_no_row_is_in_window() -> None:
    first = datetime(2026, 12, 6, 8, 22, tzinfo=timezone.utc)
    second = datetime(2026, 12, 6, 15, 5, tzinfo=timezone.utc)
    rows = [
        _consensus("a", 0, "0.60000000", status="outside_window", window="before_window", observed_at=first),
        _consensus("b", 0, "0.64000000", status="outside_window", window="before_window", observed_at=second),
    ]
    movement = line_movement(rows)
    assert (movement.observation_count, movement.open_home_prob, movement.current_home_prob) == (2, "0.60000000", "0.64000000")


def test_line_movement_counts_distinct_consensus_timestamps() -> None:
    rows = [
        _consensus("a", 30, "0.61000000"),
        _consensus("b", 30, "0.61000000", status="outside_window"),  # same instant, second row
        _consensus("c", 45, "0.62000000"),
    ]
    assert line_movement(rows).observation_count == 2


def test_line_movement_ignores_consensus_rows_that_are_not_stored_lines() -> None:
    rows = [
        _consensus("bad", 30, "0.99000000", status="invalid_odds", comparable=False),
        _consensus("inc", 35, "0.01000000", status="incomplete_market", comparable=False),
        _consensus("ok", 40, "0.60000000"),
    ]
    movement = line_movement(rows)
    assert movement.observation_count == 1
    assert movement.open_home_prob == "0.60000000"


def test_line_movement_delta_is_negative_when_home_drifts_down() -> None:
    movement = line_movement([_consensus("a", 30, "0.70000000"), _consensus("b", 45, "0.6750000")])
    assert movement.home_prob_delta == "-0.02500000"


def test_line_movement_ignores_other_kinds_and_rows_without_a_probability() -> None:
    rows = [
        _consensus("k", 31, None, kind="kalshi", bookmaker=None, comparable=False),
        _consensus("n", 32, None),
        _consensus("only", 33, "0.60000000"),
    ]
    movement = line_movement(rows)
    assert movement.observation_count == 1
    assert movement.open_home_prob == movement.current_home_prob == "0.60000000"
    assert movement.home_prob_delta == "0.00000000"


def test_line_movement_without_observations_is_all_null_with_zero_count() -> None:
    movement = line_movement([])
    assert movement.observation_count == 0
    assert movement.open_home_prob is None and movement.home_prob_delta is None and movement.last_observed_at is None


# --- team stats, four factors, injuries --------------------------------------------------------------


def test_team_stats_payload_serializes_efficiency_splits_and_four_factors() -> None:
    payload = team_stats_payload("2026-27", TABLES)
    assert sorted(payload.teams) == ["bos", "por", "uta"]  # the unknown team id is dropped
    por = payload.teams["por"]
    assert por.season is not None and (por.season.ortg, por.season.drtg, por.season.net_rtg) == (111.8, 116.0, -4.2)
    assert por.season.games == 21
    assert por.last10 is not None and por.last10.net_rtg == -0.5
    assert por.home is not None and por.home.net_rtg == -1.5
    assert por.road is None  # only the visiting split was fetched for utah
    uta = payload.teams["uta"]
    assert uta.road is not None and uta.road.net_rtg == -4.2 and uta.home is None
    factors = por.four_factors
    assert factors is not None
    assert (factors.pace, factors.efg_pct, factors.tov_pct, factors.oreb_pct, factors.dreb_pct) == (99.4, 0.5312, 0.1411, 0.2488, 0.7331)
    assert factors.ftr == 0.2543
    assert factors.three_par == 0.375  # 33 / 88
    assert uta.four_factors is not None and uta.four_factors.three_par == 0.45  # 40.5 / 90
    assert TeamStatsPayload.model_validate(payload.model_dump(mode="json")) == payload


def test_team_stats_payload_leaves_missing_tables_and_values_null() -> None:
    tables = {"advanced_season": [{"TEAM_ID": 1610612757, "GP": 5, "OFF_RATING": float("nan"), "DEF_RATING": "x", "NET_RATING": None}]}
    payload = team_stats_payload("2026-27", tables)
    por = payload.teams["por"]
    assert por.season is not None
    assert por.season.ortg is None and por.season.drtg is None and por.season.net_rtg is None
    assert por.last10 is None and por.home is None and por.road is None
    assert por.four_factors is not None and por.four_factors.efg_pct is None and por.four_factors.three_par is None
    assert team_stats_payload("2026-27", {}).teams == {}


def test_three_point_rate_needs_attempts_and_ignores_booleans() -> None:
    zero = team_stats_payload("2026-27", {"base": [{"TEAM_ID": 1610612757, "FGA": 0, "FG3A": 0}]})
    assert zero.teams["por"].four_factors is not None and zero.teams["por"].four_factors.three_par is None
    assert number(True) is None and number("1.5") is None and number(2) == 2.0 and number(float("inf")) is None


def test_injury_payload_groups_by_team_and_joins_player_minutes() -> None:
    players = player_lookup(TABLES["players"])
    payload = injury_payload("2026-12-05T17:30:00Z", INJURY_ROWS, players)
    assert sorted(payload.teams) == ["bos", "mia", "por", "uta"]  # "Not A Team" is dropped
    uta = payload.teams["uta"]
    assert uta.submitted is True and uta.game_date == "2026-12-06"
    names = {player.player_name: player for player in uta.players}
    assert set(names) == {"Jaren Jackson Jr.", "Lauri Markkanen"}  # Available is not listed
    assert names["Jaren Jackson Jr."].status == "OUT" and names["Jaren Jackson Jr."].mpg == 31.2
    assert names["Lauri Markkanen"].status == "Doubtful" and names["Lauri Markkanen"].usg_pct == 0.289
    assert names["Lauri Markkanen"].on_off_net_rtg is None
    por = {player.player_name: player for player in payload.teams["por"].players}
    assert set(por) == {"Jerami Grant", "Toumani Camara"}  # Probable is not listed; the spaceless team name matches
    assert por["Toumani Camara"].mpg is None  # no minutes row: stays null
    assert payload.teams["bos"].submitted is False and payload.teams["bos"].players == []
    assert payload.teams["mia"].game_date == "2026-12-07"


def test_injury_names_follow_display_order() -> None:
    assert display_name("Jackson Jr., Jaren") == "Jaren Jackson Jr."
    assert display_name("Wembanyama, Victor") == "Victor Wembanyama"
    assert display_name("Nene") == "Nene"


def test_injury_payload_with_no_rows_has_no_teams() -> None:
    assert injury_payload(None, []).teams == {}


def test_injury_summary_counts_and_notable_names_by_minutes() -> None:
    payload = injury_payload("2026-12-05T17:30:00Z", INJURY_ROWS, player_lookup(TABLES["players"]))
    inputs = MatchupInputs(injuries=payload)
    summary = build_summary(None, None, inputs, away_id="uta", home_id="por", game_date=SLATE_DAY).injury_summary
    assert summary is not None and summary.away is not None and summary.home is not None
    assert (summary.away.out_count, summary.away.doubtful_count, summary.away.questionable_count) == (1, 1, 0)
    assert summary.away.notable_players == ["Lauri Markkanen", "Jaren Jackson Jr."]  # most minutes first
    assert (summary.home.out_count, summary.home.questionable_count) == (1, 1)
    assert summary.home.notable_players[0] == "Jerami Grant"  # the only player with minutes


def test_injuries_are_unknown_not_healthy_when_unsubmitted_missing_or_for_another_date() -> None:
    payload = injury_payload(None, INJURY_ROWS)
    inputs = MatchupInputs(injuries=payload)
    # boston has not submitted; atlanta is not on the report at all
    assert build_summary(None, None, inputs, away_id="bos", home_id="atl", game_date=SLATE_DAY).injury_summary is None
    # utah's report is for Dec 6, so a Dec 8 game gets nothing from it
    assert build_summary(None, None, inputs, away_id="uta", home_id="por", game_date=date(2026, 12, 8)).injury_summary is None
    # one side known is enough to show that side and leave the other null
    mixed = build_summary(None, None, inputs, away_id="bos", home_id="por", game_date=SLATE_DAY).injury_summary
    assert mixed is not None and mixed.away is None and mixed.home is not None


def test_snapshot_serializes_the_three_blocks_for_a_game() -> None:
    stats = team_stats_payload("2026-27", TABLES)
    injuries = injury_payload("2026-12-05T17:30:00Z", INJURY_ROWS, player_lookup(TABLES["players"]))
    inputs = MatchupInputs(team_stats=stats, team_stats_at="2026-12-05T18:00:00Z", injuries=injuries, injuries_at="2026-12-05T18:00:00Z")
    games = [_game("0000000001", _day(6, 20), "por", "uta")]
    snapshot = build_snapshot(
        RestIndex(games).context(games[0]),
        line_movement([]),
        inputs,
        away_id="uta",
        home_id="por",
        game_date=SLATE_DAY,
    )
    body = snapshot.model_dump(mode="json")
    assert set(body) == {
        "schedule",
        "line_movement",
        "efficiency",
        "four_factors",
        "injuries",
        "team_stats_captured_at",
        "injuries_captured_at",
    }
    assert body["efficiency"]["away"]["split_label"] == "Road" and body["efficiency"]["home"]["split_label"] == "Home"
    assert body["efficiency"]["away"]["split"]["net_rtg"] == -4.2  # utah's road split
    assert body["efficiency"]["home"]["split"]["net_rtg"] == -1.5  # portland's home split
    assert body["four_factors"]["home"]["three_par"] == 0.375
    assert [p["player_name"] for p in body["injuries"]["away"]["players"]] == ["Jaren Jackson Jr.", "Lauri Markkanen"]
    assert body["injuries"]["home"]["players"][0]["status"] == "OUT"  # OUT sorts before Questionable
    assert body["injuries_captured_at"] == "2026-12-05T18:00:00Z"
    assert MatchupSnapshot.model_validate(body) == snapshot


def test_snapshot_falls_back_to_nulls_without_stored_data() -> None:
    empty = build_snapshot(None, line_movement([]), None, away_id="uta", home_id="por", game_date=SLATE_DAY)
    body = empty.model_dump(mode="json")
    assert body["schedule"] is None and body["efficiency"] is None and body["four_factors"] is None and body["injuries"] is None
    assert body["line_movement"]["observation_count"] == 0
    partial = build_snapshot(
        None,
        None,
        MatchupInputs(team_stats=team_stats_payload("2026-27", TABLES), team_stats_at="t"),
        away_id="uta",
        home_id="atl",  # atlanta has no row
        game_date=SLATE_DAY,
    )
    assert partial.efficiency is not None and partial.efficiency.home is None and partial.efficiency.away is not None
    assert partial.four_factors is not None and partial.four_factors.home is None
    assert partial.injuries is None


# --- store -----------------------------------------------------------------------------------------


def _stats_snapshot(at: datetime = MOMENT) -> StoredSnapshot:
    return make_snapshot("team_stats", at, team_stats_payload("2026-27", TABLES))


def test_snapshot_ids_are_stable_and_distinguish_content_and_time() -> None:
    assert _stats_snapshot().snapshot_id == _stats_snapshot().snapshot_id
    assert _stats_snapshot().snapshot_id != _stats_snapshot(MOMENT + timedelta(hours=1)).snapshot_id
    assert _stats_snapshot().captured_at == "2026-12-05T18:00:00Z"


def test_local_store_is_idempotent_and_returns_the_newest_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "snapshots.jsonl"
    older, newer = _stats_snapshot(), _stats_snapshot(MOMENT + timedelta(hours=2))
    assert append_local(older, path) == "persisted"
    assert append_local(older, path) == "duplicate"
    assert append_local(newer, path) == "persisted"
    assert len(path.read_text().splitlines()) == 2
    assert latest_local("team_stats", path) == newer
    assert latest_local("injuries", path) is None


def test_local_store_skips_a_corrupt_line_and_keeps_the_rest(tmp_path: Path) -> None:
    path = tmp_path / "snapshots.jsonl"
    append_local(_stats_snapshot(), path)
    with path.open("a") as handle:
        handle.write("{not json}\n")
    assert latest_local("team_stats", path) == _stats_snapshot()


def test_journal_mode_reads_snapshots_from_the_local_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "snapshots.jsonl"
    append_local(_stats_snapshot(), path)
    append_local(make_snapshot("injuries", MOMENT, injury_payload("2026-12-05T17:30:00Z", INJURY_ROWS)), path)
    monkeypatch.delenv("NBA_READ_SOURCE", raising=False)
    inputs = load_matchup_inputs(path)
    assert inputs.team_stats is not None and inputs.team_stats_at == "2026-12-05T18:00:00Z"
    assert inputs.injuries is not None and "uta" in inputs.injuries.teams
    missing = load_matchup_inputs(tmp_path / "absent.jsonl")
    assert missing.team_stats is None and missing.injuries is None and missing.team_stats_at is None


def test_an_invalid_stored_payload_reads_as_null(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "snapshots.jsonl"
    bad = StoredSnapshot(snapshot_id="x" * 32, kind="team_stats", captured_at="2026-12-05T18:00:00Z", payload={"teams": 5})
    path.write_text(bad.model_dump_json() + "\n")
    monkeypatch.delenv("NBA_READ_SOURCE", raising=False)
    inputs = load_matchup_inputs(path)
    assert inputs.team_stats is None and inputs.team_stats_at is None


def _cloud(monkeypatch: pytest.MonkeyPatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setenv("NBA_READ_SOURCE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "key")
    monkeypatch.setattr(matchup_store, "_client", lambda: httpx.Client(transport=httpx.MockTransport(record)))
    matchup_store.clear_cache()
    return seen


def test_supabase_mode_reads_the_latest_snapshot_per_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = _stats_snapshot()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/nba_matchup_snapshots" and request.method == "GET"
        kind = request.url.params["kind"]
        assert request.url.params["order"].startswith("captured_at.desc") and request.url.params["limit"] == "1"
        return httpx.Response(200, json=[stored.model_dump(mode="json")] if kind == "eq.team_stats" else [])

    seen = _cloud(monkeypatch, handler)
    inputs = load_matchup_inputs()
    assert inputs.team_stats is not None and inputs.injuries is None
    assert len(seen) == 2
    load_matchup_inputs()  # served from the 60 second cache
    assert len(seen) == 2


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(404, json={"message": "relation does not exist"}),
        lambda request: httpx.Response(500, text="boom"),
        lambda request: httpx.Response(200, text="not json"),
        lambda request: httpx.Response(200, json={"unexpected": "object"}),
        lambda request: httpx.Response(200, json=[{"snapshot_id": "x"}]),
    ],
    ids=["missing-table", "server-error", "non-json", "wrong-shape", "invalid-row"],
)
def test_supabase_failures_read_as_null_and_never_raise(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    _cloud(monkeypatch, handler)
    inputs = load_matchup_inputs()
    assert inputs.team_stats is None and inputs.injuries is None


def test_a_network_error_and_missing_credentials_read_as_null(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    _cloud(monkeypatch, unreachable)
    assert load_matchup_inputs().team_stats is None
    from config import settings

    monkeypatch.delenv("SUPABASE_URL")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY")
    monkeypatch.setattr(settings, "supabase_url", None)
    monkeypatch.setattr(settings, "supabase_key", None)
    matchup_store.clear_cache()
    assert load_matchup_inputs().team_stats is None


def test_live_sender_posts_with_ignore_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _cloud(monkeypatch, lambda request: httpx.Response(201))
    client, send = matchup_store.live_snapshot_sender()
    with client:
        assert send(_stats_snapshot()) == "persisted"
    request = seen[0]
    assert request.method == "POST" and request.url.path == "/rest/v1/nba_matchup_snapshots"
    assert request.headers["prefer"] == "resolution=ignore-duplicates,return=minimal"
    assert json.loads(request.content)["kind"] == "team_stats"


def test_live_sender_raises_snapshot_error_on_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    _cloud(monkeypatch, lambda request: httpx.Response(404, json={"message": "no table"}))
    client, send = matchup_store.live_snapshot_sender()
    with client, pytest.raises(SnapshotError, match="http 404"):
        send(_stats_snapshot())


# --- GET endpoints never call a provider -----------------------------------------------------------


def test_get_endpoints_expose_matchup_fields_without_provider_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from services.nba import slate as slate_module

    schedule = tmp_path / "schedule.json"
    schedule.write_text(
        json.dumps(
            {
                "leagueSchedule": {
                    "gameDates": [
                        {
                            "gameDate": "12/05/2026",
                            "games": [_card("0022600001", "2026-12-06T00:30:00Z", "por", "lal", "12/05/2026")],
                        },
                        {
                            "gameDate": "12/06/2026",
                            "games": [_card("0022600002", "2026-12-06T20:00:00Z", "por", "uta", "12/06/2026")],
                        },
                    ]
                }
            }
        )
    )
    snapshots = tmp_path / "snapshots.jsonl"
    append_local(_stats_snapshot(), snapshots)
    append_local(make_snapshot("injuries", MOMENT, injury_payload("2026-12-05T17:30:00Z", INJURY_ROWS, player_lookup(TABLES["players"]))), snapshots)
    monkeypatch.setattr(matchup_store, "MATCHUP_PATH", snapshots)
    monkeypatch.setattr(slate_module, "SCHEDULE_PATH", schedule)
    monkeypatch.setattr(slate_module, "_CACHE", None)
    monkeypatch.setattr(slate_module, "OBSERVATION_PATH", tmp_path / "observations.jsonl")
    monkeypatch.setattr("services.nba.game_view.OBSERVATION_PATH", tmp_path / "observations.jsonl")
    monkeypatch.setattr(slate_module, "RESULTS_PATH", tmp_path / "absent.json")
    monkeypatch.setattr("services.nba.game_view.RESULTS_PATH", tmp_path / "absent.json")
    monkeypatch.delenv("NBA_READ_SOURCE", raising=False)
    app = FastAPI()
    app.include_router(game_router.router)
    client = TestClient(app)

    listing = client.get("/nba/games").json()
    by_id = {game["official_game_id"]: game for game in listing["games"]}
    summary = by_id["0022600002"]["matchup_summary"]
    assert summary["schedule"]["home"]["rest_days"] == 0 and summary["schedule"]["home"]["is_b2b"] is True
    assert summary["schedule"]["away"]["rest_days"] is None and summary["schedule"]["rest_edge"] is None
    assert summary["line_movement"]["observation_count"] == 0
    assert summary["injury_summary"]["away"]["out_count"] == 1
    assert set(summary) == {"schedule", "line_movement", "injury_summary"}
    assert "efficiency" not in summary  # Tier 1 stays lightweight

    detail = client.get("/nba/games/0022600002").json()
    snapshot = detail["matchup_snapshot"]
    assert snapshot["efficiency"]["home"]["split_label"] == "Home"
    assert snapshot["four_factors"]["away"]["three_par"] == 0.45
    assert snapshot["injuries"]["away"]["players"][0]["player_name"] == "Jaren Jackson Jr."
    assert snapshot["schedule"]["home"]["rest_days"] == 0
    # additive: every pre-existing top-level key is still present
    assert {"game", "teams", "matchup", "markets", "kalshi", "history", "model", "notes", "movement"} <= set(detail)


def _card(game_id: str, tip: str, home: str, away: str, date_text: str) -> dict:
    from domain.nba_teams import team_by_tricode

    def side(team_id: str) -> dict:
        team = team_by_tricode(team_id)
        assert team is not None
        return {"teamId": int(team.nba_team_id), "teamTricode": team.tricode}

    return {
        "gameId": game_id,
        "gameStatus": 1,
        "gameStatusText": "7:00 pm ET",
        "gameDate": date_text,
        "gameDateTimeUTC": tip,
        "seasonType": "Regular Season",
        "homeTeam": side(home),
        "awayTeam": side(away),
    }


def test_game_view_without_a_schedule_index_has_null_rest() -> None:
    game = _game("0022601300", "2026-12-07T00:00:00Z", "atl", "bos")
    view = build_game_view("0022601300", [], None, schedule=game, now=NOW)
    assert view.matchup_snapshot is not None
    assert view.matchup_snapshot.schedule is None and view.matchup_snapshot.efficiency is None


# --- fetch (fake providers) -------------------------------------------------------------------------


def _tables(spec: TableSpec) -> list[dict]:
    return TABLES[spec.name]


def _report(moment: datetime) -> tuple[str | None, list[dict]]:
    return "2026-12-05T17:30:00Z", INJURY_ROWS


def test_season_label_rolls_over_in_october() -> None:
    assert season_label(datetime(2026, 12, 5, tzinfo=timezone.utc)) == "2026-27"
    assert season_label(datetime(2027, 4, 1, tzinfo=timezone.utc)) == "2026-27"
    assert season_label(datetime(2026, 10, 20, tzinfo=timezone.utc)) == "2026-27"
    assert season_label(datetime(2027, 10, 20, tzinfo=timezone.utc)) == "2027-28"


def test_table_specs_request_season_last_ten_and_the_home_road_splits() -> None:
    specs = {spec.name: spec.params for spec in table_specs("2026-27")}
    assert specs["advanced_last10"]["last_n_games"] == 10
    assert specs["advanced_home"]["location_nullable"] == "Home" and specs["advanced_road"]["location_nullable"] == "Road"
    assert specs["advanced_season"]["measure_type_detailed_defense"] == "Advanced"
    assert specs["four_factors"]["measure_type_detailed_defense"] == "Four Factors"
    assert all(spec["season"] == "2026-27" for spec in specs.values())


def test_collect_stores_both_snapshots_when_every_fetcher_works() -> None:
    result = collect_matchup(MOMENT, table_fetch=_tables, injury_fetch=_report)
    assert [snapshot.kind for snapshot in result.snapshots] == ["team_stats", "injuries"]
    assert result.warnings == []
    injuries = InjuryPayload.model_validate(result.snapshots[1].payload)
    assert injuries.teams["uta"].players[0].mpg is not None  # joined from the player table


def test_a_failed_table_warns_and_the_rest_still_store() -> None:
    def flaky(spec: TableSpec) -> list[dict]:
        if spec.name == "advanced_last10":
            raise TimeoutError("read timed out")
        return TABLES[spec.name]

    result = collect_matchup(MOMENT, table_fetch=flaky, injury_fetch=_report)
    assert result.warnings == ["team stats table advanced_last10 was not fetched (retryable: TimeoutError)"]
    stats = TeamStatsPayload.model_validate(result.snapshots[0].payload)
    assert stats.teams["por"].last10 is None and stats.teams["por"].season is not None


def test_every_table_failing_stores_no_team_snapshot_but_still_tries_injuries() -> None:
    def down(spec: TableSpec) -> list[dict]:
        raise FetcherUnavailable("nba_api is not installed")

    result = collect_matchup(MOMENT, table_fetch=down, injury_fetch=_report)
    assert [snapshot.kind for snapshot in result.snapshots] == ["injuries"]
    assert any("advanced_season" in warning and "fatal: FetcherUnavailable" in warning for warning in result.warnings)
    assert "team stats snapshot was not stored: no table returned team rows" in result.warnings


def test_a_failed_injury_report_keeps_the_team_snapshot() -> None:
    def no_report(moment: datetime) -> tuple[str | None, list[dict]]:
        raise FetcherUnavailable("pypdf is not installed; run `uv sync --extra collector`")

    result = collect_matchup(MOMENT, table_fetch=_tables, injury_fetch=no_report)
    assert [snapshot.kind for snapshot in result.snapshots] == ["team_stats"]
    assert result.warnings == ["injury report was not fetched (fatal: FetcherUnavailable)"]


def test_live_injury_fetch_reports_the_publish_time_and_the_rows_the_payload_reads(monkeypatch) -> None:
    from services.nba import injury_report as ir
    from services.nba.matchup_fetch import live_injury_fetch

    published = datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)
    record = ir.InjuryRecord(
        game_date=date(2026, 12, 6), game_time="05:00 (ET)", matchup="MIL@UTA", team="Utah Jazz", team_id="uta",
        player_name="Jaren Jackson Jr.", status="Out", reason="Injury/Illness - Right MCL Tear", submitted=True,
        report_time=published,
    )  # fmt: skip
    seen: dict[str, datetime] = {}

    agents: list[str] = []

    def fake_discover(now: datetime, client: object) -> ir.InjuryReport:
        seen["now"] = now
        agents.append(client.headers["user-agent"])  # type: ignore[attr-defined]
        return ir.InjuryReport(report_time=published, source_url="https://example.test/r.pdf", pages=1, records=[record])

    monkeypatch.setattr(ir, "discover_latest", fake_discover)
    fetched_at = datetime(2026, 12, 6, 9, 14, tzinfo=timezone.utc)
    report_at, rows = live_injury_fetch(fetched_at)
    assert seen["now"] == fetched_at
    assert agents[0].startswith("python-httpx/")  # the league's CDN stalls on an unrecognized User-Agent
    assert report_at == "2026-12-06T09:00:00Z"  # when it was published, not when it was fetched
    assert rows[0]["Player Name"] == "Jaren Jackson Jr." and rows[0]["Team"] == "Utah Jazz" and rows[0]["Game Date"] == "12/06/2026"
    payload = injury_payload(report_at, rows)
    assert payload.report_at == report_at and payload.teams["uta"].players[0].status == "OUT"


def test_injury_fetch_failures_are_categorized_by_whether_a_retry_can_help() -> None:
    from services.nba.injury_report import InvalidReport, NoReportAvailable, ReportFetchError
    from services.nba.matchup_fetch import _category

    assert _category(ReportFetchError("timed out")) == "retryable: ReportFetchError"
    assert _category(NoReportAvailable("none")) == "fatal: NoReportAvailable"
    assert _category(InvalidReport("bad")) == "fatal: InvalidReport"


def test_an_empty_injury_report_stores_nothing_and_warns() -> None:
    result = collect_matchup(MOMENT, table_fetch=_tables, injury_fetch=lambda moment: (None, []))
    assert [snapshot.kind for snapshot in result.snapshots] == ["team_stats"]
    assert result.warnings == ["injury snapshot was not stored: the report had no team rows"]


# --- refresh wiring ---------------------------------------------------------------------------------


def _fake_matchup(moment: datetime):
    return collect_matchup(moment, table_fetch=_tables, injury_fetch=_report)


def test_refresh_stores_snapshots_locally_and_pushes_them(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    pushed: list[StoredSnapshot] = []

    def sender(snapshot: StoredSnapshot) -> str:
        pushed.append(snapshot)
        return "persisted"

    path = tmp_path / "snapshots.jsonl"
    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, matchup=_fake_matchup, matchup_path=path, snapshot_sender=sender)
    assert summary.ok and summary.warnings == []
    assert latest_local("team_stats", path) is not None and latest_local("injuries", path) is not None
    assert sorted(snapshot.kind for snapshot in pushed) == ["injuries", "team_stats"]


def test_refresh_is_idempotent_for_the_same_snapshot(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    path = tmp_path / "snapshots.jsonl"
    for attempt in range(2):
        run_dir = tmp_path / f"run{attempt}"
        run_dir.mkdir()
        _run(run_dir, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, matchup=_fake_matchup, matchup_path=path, snapshot_sender=lambda s: "persisted")
    assert len(path.read_text().splitlines()) == 2  # one team_stats and one injuries line, not four


def test_a_matchup_failure_never_blocks_pricing(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)

    def broken(moment: datetime):
        raise RuntimeError("stats.nba.com is down")

    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, matchup=broken, matchup_path=tmp_path / "s.jsonl", snapshot_sender=lambda s: "persisted")
    assert summary.ok and summary.games_priced == 1
    assert summary.warnings == ["matchup snapshots were not fetched (RuntimeError)"]


def test_a_snapshot_sync_failure_warns_and_keeps_the_local_copy(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    path = tmp_path / "snapshots.jsonl"

    def refused(snapshot: StoredSnapshot) -> str:
        raise SnapshotError("snapshot write failed: http 404")

    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, matchup=_fake_matchup, matchup_path=path, snapshot_sender=refused)
    assert summary.ok
    assert summary.warnings == ["matchup snapshot sync failed: snapshot write failed: http 404"]
    assert latest_local("team_stats", path) is not None


def test_fetch_warnings_reach_the_refresh_summary(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)

    def no_report(moment: datetime) -> tuple[str | None, list[dict]]:
        raise FetcherUnavailable("missing")

    def partial(moment: datetime):
        return collect_matchup(moment, table_fetch=_tables, injury_fetch=no_report)

    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip, matchup=partial, matchup_path=tmp_path / "s.jsonl", snapshot_sender=lambda s: "persisted")
    assert summary.ok and summary.warnings == ["injury report was not fetched (fatal: FetcherUnavailable)"]


def test_the_default_fetch_in_tests_is_the_stub_and_writes_nothing(tmp_path: Path) -> None:
    tip = NOW + timedelta(hours=9)
    summary, _ = _run(tmp_path, Spy(_payload(tip, NOW - timedelta(minutes=2))), tip)
    assert summary.ok and summary.warnings == []
    assert not matchup_store.MATCHUP_PATH.exists()
