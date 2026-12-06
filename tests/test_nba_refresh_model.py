"""``_predictions`` against the real ``predict_upcoming``. Nothing here replaces its signature.

The refresh once called ``predict_upcoming(event, results, moment)``, which raised ``TypeError`` on every
run. A broad ``except Exception`` turned that into a warning, and every game stored a ``model_missing``
row. These tests call the real function with frozen histories so that mismatch cannot return unnoticed.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from services.nba.evaluate import ELO_VERSION, MIN_TEAM_GAMES
from services.nba.prospective import AppendLog
from services.nba.refresh import _predictions, refresh_slate
from services.nba.results import CompletedGame
from tests.test_nba_refresh import NOW, Spy, _paths, _payload, _upcoming

TIP = NOW + timedelta(hours=9)
GAME_ID = "0022601300"  # the schedule card built by test_nba_refresh._upcoming (ATL home, BOS away)
OPPONENTS = ("nyk", "mia", "chi", "dal", "den", "phx")


def _final(index: int, home: str, away: str, start: datetime, *, home_won: bool = True) -> CompletedGame:
    return CompletedGame(
        source_key=f"frozen-{index}-{home}-{away}",
        identity_source="bref_boxscore",
        canonical_key=f"bref:frozen-{index}",
        season_start_year=2026,
        league_date=start.date(),
        start_time=start,
        home_id=home,
        away_id=away,
        home_name=home,
        away_name=away,
        home_score=110 if home_won else 100,
        away_score=100 if home_won else 110,
    )


def _history(per_team: int = MIN_TEAM_GAMES + 2) -> list[CompletedGame]:
    """Frozen finals before tip: ``per_team`` games for each of BOS and ATL against fixed opponents."""

    games: list[CompletedGame] = []
    start = datetime(2026, 11, 1, 1, 0, tzinfo=timezone.utc)
    for index in range(per_team):
        opponent = OPPONENTS[index % len(OPPONENTS)]
        games.append(_final(2 * index, "bos", opponent, start + timedelta(days=2 * index), home_won=index % 3 != 0))
        games.append(_final(2 * index + 1, opponent, "atl", start + timedelta(days=2 * index, hours=3), home_won=index % 2 == 0))
    return games


def test_predictions_call_the_real_signature_and_return_the_champion_prediction_by_game_id() -> None:
    events = _upcoming(TIP)
    found, warnings = _predictions(events, NOW, _history(), None)

    assert warnings == []
    assert list(found) == [GAME_ID]
    elo = found[GAME_ID]
    assert elo.model_version == ELO_VERSION
    assert elo.status == "issued"
    assert elo.predicted_at == NOW
    assert elo.canonical_game_id == (events[0].canonical_key or f"nba:{GAME_ID}")
    assert elo.home_win_probability is not None and elo.away_win_probability is not None
    assert abs(elo.home_win_probability + elo.away_win_probability - Decimal(1)) < Decimal("0.0001")
    assert elo.data_cutoff is not None and elo.data_cutoff < TIP


def test_a_thin_history_stores_an_abstained_prediction_not_a_warning() -> None:
    found, warnings = _predictions(_upcoming(TIP), NOW, [], None)

    assert warnings == []
    assert found[GAME_ID].status == "abstained"
    assert found[GAME_ID].home_win_probability is None


def test_finals_that_begin_at_or_after_tip_never_reach_the_model() -> None:
    clean, _ = _predictions(_upcoming(TIP), NOW, _history(), None)
    later = _final(900, "bos", "nyk", TIP + timedelta(days=1))
    same_tip = _final(901, "nyk", "atl", TIP)
    polluted, warnings = _predictions(_upcoming(TIP), NOW, [*_history(), later, same_tip], None)

    assert warnings == []  # predict_upcoming refuses such history, so the filter must remove it
    assert polluted[GAME_ID].home_win_probability == clean[GAME_ID].home_win_probability


def test_supplied_predictions_are_returned_unchanged_without_calling_the_model() -> None:
    supplied, _ = _predictions(_upcoming(TIP), NOW, _history(), None)
    again, warnings = _predictions(_upcoming(TIP), NOW, [], supplied)

    assert again is supplied and warnings == []


def _write_results(path: Path, games: list[CompletedGame]) -> None:
    path.write_text(json.dumps({"games": [game.model_dump(mode="json") for game in games]}))


def _refresh(tmp_path: Path, games: list[CompletedGame]):
    paths = _paths(tmp_path)
    _write_results(paths["results_path"], games)
    return refresh_slate(
        now=NOW,
        games_page=lambda day: {"leagueSchedule": {"gameDates": []}},
        odds=Spy(_payload(TIP, NOW - timedelta(minutes=2))),
        kalshi=lambda events: ({}, {}, {}, 0),
        sender=lambda function, body: "persisted",
        upcoming=_upcoming(TIP),
        predictions=None,
        **paths,
    )


def test_refresh_stores_a_real_model_row_and_no_model_missing_rows(tmp_path: Path) -> None:
    summary = _refresh(tmp_path, _history())

    assert summary.ok
    assert not [warning for warning in summary.warnings if "model estimate" in warning]
    rows = AppendLog(tmp_path / "observations.jsonl").observations()
    models = [row for row in rows if row.kind == "model"]
    assert len(models) == 1
    assert models[0].status != "model_missing"
    assert models[0].model_version == ELO_VERSION
    assert models[0].home_probability is not None
    assert not [row for row in rows if row.status == "model_missing"]


def test_refresh_with_a_thin_history_stores_an_honest_abstention(tmp_path: Path) -> None:
    summary = _refresh(tmp_path, _history(per_team=2))

    assert summary.ok
    assert not [warning for warning in summary.warnings if "model estimate" in warning]
    rows = AppendLog(tmp_path / "observations.jsonl").observations()
    models = [row for row in rows if row.kind == "model"]
    assert len(models) == 1
    assert models[0].status != "model_missing"
    assert models[0].home_probability is None
