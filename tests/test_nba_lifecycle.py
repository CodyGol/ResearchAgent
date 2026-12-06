"""Missed windows, wake recovery, and outcome reconciliation."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from domain.sports import EventStatus
from services.nba.elo import ELO_VERSION
from services.nba.games_page import schedule_document
from services.nba.prospective import AppendLog, CollectionRun, ProspectiveObservation, current_odds_url
from services.nba.reliability import (
    awake_seconds,
    decide_collection,
    first_comparison_problems,
    lifecycle_document,
    missed_window_records,
    notify_window,
    reconcile,
)
from services.nba.results import CompletedGame, finals_from_league_schedule
from services.nba.schedule import parse_nba_schedule

TIP = datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 4, 0, 25, tzinfo=timezone.utc)


def test_sleep_gap_records_machine_unavailability_and_does_not_request_odds() -> None:
    event = _event()
    runs = [_run(datetime(2026, 12, 3, 22, 19, tzinfo=timezone.utc), 0), _run(NOW, 0)]
    missed = missed_window_records([event], [], runs, NOW)
    assert [row.detail for row in missed] == ["machine_unavailable"]
    assert missed[0].status == "missed_window"
    assert missed[0].home_american is None
    assert missed[0].yes_ask is None
    decision = decide_collection([event], NOW, [], runs, quota_remaining=100)
    assert decision.request_odds is False
    assert decision.skip_reason == "window_passed"


def test_provider_failure_is_distinct_from_a_sleep_gap() -> None:
    event = _event()
    during = _run(TIP - timedelta(minutes=15), 503)
    missed = missed_window_records([event], [], [during], NOW)
    assert missed[0].detail == "provider_failure"
    decision = decide_collection([event], NOW, [], [during], quota_remaining=100)
    assert decision.request_odds is False


def test_wake_recovery_records_the_miss_once_and_does_not_replay_it(tmp_path) -> None:
    event = _event()
    runs = [_run(datetime(2026, 12, 3, 22, 19, tzinfo=timezone.utc), 0)]
    first = missed_window_records([event], [], runs, NOW)
    second = missed_window_records([event], first, runs, NOW)
    assert second == []
    log = AppendLog(tmp_path / "observations.jsonl")
    assert log.append(first[0]) == "persisted"
    assert log.append(first[0]) == "duplicate"
    decision = decide_collection([event], NOW, log.observations(), runs, quota_remaining=100)
    assert decision.request_odds is False


def test_duplicate_reconciliation_keeps_the_first_outcome(tmp_path) -> None:
    event = _event()
    final = _final(event)
    later = TIP + timedelta(hours=6)
    first = reconcile([event], [], [final], later)
    second = reconcile([event], first, [final], later + timedelta(minutes=10))
    assert first[0].observation_id == second[0].observation_id
    assert first[0].status == "final"
    assert first[0].reconciled_at == later
    log = AppendLog(tmp_path / "observations.jsonl")
    assert log.append(first[0]) == "persisted"
    assert log.append(second[0]) == "duplicate"
    assert log.observations()[0].reconciled_at == later


def test_delayed_final_is_not_created_because_tipoff_passed() -> None:
    event = _event()
    assert reconcile([event], [], [], TIP + timedelta(hours=1)) == []
    unresolved = reconcile([event], [], [], TIP + timedelta(hours=5))
    assert unresolved[0].status == "unresolved"
    assert unresolved[0].home_score is None
    playing = event.model_copy(update={"status": EventStatus.IN_PROGRESS})
    assert reconcile([playing], [], [], TIP + timedelta(hours=5)) == []
    finished = event.model_copy(update={"status": EventStatus.FINAL})
    assert reconcile([finished], [], [], TIP + timedelta(hours=5)) == []


def test_postponed_canceled_and_conflicting_results_do_not_invent_scores() -> None:
    event = _event()
    later = TIP + timedelta(hours=6)
    postponed = event.model_copy(update={"status": EventStatus.POSTPONED})
    canceled = event.model_copy(update={
        "status": EventStatus.CANCELED,
        "id": "evt_nba_0022600002",
        "provider_ids": {"nba": "0022600002"},
        "canonical_key": "nba:0022600002",
    })
    suspended = event.model_copy(update={
        "status": EventStatus.SUSPENDED,
        "id": "evt_nba_0022600003",
        "provider_ids": {"nba": "0022600003"},
        "canonical_key": "nba:0022600003",
    })
    labeled = reconcile([postponed, canceled, suspended], [], [], later)
    assert {row.status for row in labeled} == {"postponed", "canceled", "suspended"}
    assert all(row.home_score is None for row in labeled)
    conflict = reconcile([postponed], [], [_final(event)], later)
    assert conflict[0].status == "conflicting_result"
    assert conflict[0].home_score is None


def test_missing_official_score_is_not_a_final() -> None:
    document = schedule_document({
        "selectedDate": "2026-12-03",
        "gameCardFeed": {"modules": [{"cards": [{"cardData": {
            "gameId": "0022600001",
            "gameStatus": 3,
            "gameStatusText": "Final",
            "gameTimeUtc": "2026-12-04T00:30:00Z",
            "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
            "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK"},
        }}]}]},
    })
    parsed = finals_from_league_schedule(document)
    assert parsed.games == []
    assert any(item.reason == "missing_score" for item in parsed.rejections)


def test_games_page_final_score_reconciles_by_official_id() -> None:
    document = schedule_document({
        "selectedDate": "2026-12-03",
        "gameCardFeed": {"modules": [{"cards": [{"cardData": {
            "gameId": "0022600001",
            "gameStatus": 3,
            "gameStatusText": "Final",
            "gameTimeUtc": "2026-12-04T00:30:00Z",
            "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS", "score": 125},
            "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK", "score": 121},
        }}]}]},
    })
    event = parse_nba_schedule(document).events[0]
    final = finals_from_league_schedule(document).games[0]
    assert final.source_key == "0022600001"
    outcome = reconcile([event], [], [final], TIP + timedelta(hours=6))[0]
    assert outcome.status == "final"
    assert outcome.home_score == 125
    assert outcome.away_score == 121
    assert outcome.official_game_id == "0022600001"


def test_suspended_text_is_an_outcome_without_a_score() -> None:
    event = parse_nba_schedule(schedule_document({
        "selectedDate": "2026-12-03",
        "gameCardFeed": {"modules": [{"cards": [{"cardData": {
            "gameId": "0022600001",
            "gameStatus": 1,
            "gameStatusText": "Suspended",
            "gameTimeUtc": "2026-12-04T00:30:00Z",
            "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
            "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK"},
        }}]}]},
    })).events[0]
    assert event.status is EventStatus.SUSPENDED
    outcome = reconcile([event], [], [], TIP + timedelta(hours=6))[0]
    assert outcome.status == "suspended"
    assert outcome.home_score is None


def test_original_priced_observation_is_not_modified() -> None:
    event = _event()
    priced = _priced()
    before = priced.model_dump(mode="json")
    missed = missed_window_records([event], [priced], [], NOW)
    assert priced.model_dump(mode="json") == before
    assert missed[0].home_american is None
    final = reconcile([event], [priced], [_final(event)], TIP + timedelta(hours=6))
    assert priced.model_dump(mode="json") == before
    assert final[0].kind == "outcome"
    assert final[0].home_probability is None


def test_lifecycle_report_repeats_for_the_same_rows() -> None:
    event = _event()
    priced = _priced()
    runs = [_run(datetime(2026, 12, 3, 22, 19, tzinfo=timezone.utc), 0), _run(NOW, 0)]
    first = lifecycle_document([priced], runs, [event], NOW)
    assert lifecycle_document([priced], runs, [event], NOW) == first
    missed = missed_window_records([event], [priced], runs, NOW)
    second = lifecycle_document([priced, *missed], runs, [event], NOW)
    assert second != first
    assert "machine_unavailable" in second
    assert lifecycle_document([priced, *missed], runs, [event], NOW) == second
    assert "cannot guarantee collection" in second


def test_awake_hold_and_notice_cover_only_the_approach_to_a_window() -> None:
    tip = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
    assert awake_seconds(datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc), tip) is None
    assert notify_window(datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc), tip, False) is False
    approaching = datetime(2026, 12, 4, 2, 20, tzinfo=timezone.utc)
    assert awake_seconds(approaching, tip) is not None
    assert notify_window(approaching, tip, False) is True
    assert notify_window(approaching, tip, True) is False
    inside = datetime(2026, 12, 4, 2, 45, tzinfo=timezone.utc)
    assert awake_seconds(inside, tip) is not None
    assert notify_window(inside, tip, False) is False
    assert awake_seconds(datetime(2026, 12, 4, 2, 51, tzinfo=timezone.utc), tip) is None


def test_portland_comparison_shape_and_the_stored_log() -> None:
    assert first_comparison_problems(_portland_rows()) == []
    changed = _portland_rows()
    changed[0].home_probability = Decimal("0.50000000")
    assert first_comparison_problems(changed)
    path = Path("data/nba/prospective/observations.jsonl")
    if not path.exists():
        return
    assert first_comparison_problems(AppendLog(path).observations()) == []


def _event():
    return parse_nba_schedule(schedule_document({
        "selectedDate": "2026-12-03",
        "gameCardFeed": {"modules": [{"cards": [{"cardData": {
            "gameId": "0022600001",
            "gameStatus": 1,
            "gameStatusText": "7:30 pm ET",
            "gameTimeUtc": "2026-12-04T00:30:00Z",
            "homeTeam": {"teamId": 1610612738, "teamTricode": "BOS"},
            "awayTeam": {"teamId": 1610612752, "teamTricode": "NYK"},
        }}]}]},
    })).events[0]


def _final(event) -> CompletedGame:
    return CompletedGame(
        source_key="0022600001",
        identity_source="nba_game_id",
        canonical_key=event.canonical_key or "nba:0022600001",
        season_start_year=2026,
        league_date=event.game_date,
        start_time=event.start_time,
        home_id=event.home.id,
        away_id=event.away.id,
        home_name=event.home.name,
        away_name=event.away.name,
        home_score=118,
        away_score=109,
    )


def _priced() -> ProspectiveObservation:
    return ProspectiveObservation(
        observation_id="priced",
        official_game_id="0022600001",
        league_date="2026-12-03",
        home_id="bos",
        away_id="nyk",
        tipoff=TIP,
        kind="sportsbook",
        market_type="h2h",
        status="outside_window",
        window="before_window",
        comparable=False,
        observed_at=TIP - timedelta(hours=4),
        bookmaker="example",
        home_american=-400,
        away_american=320,
    )


def _run(moment: datetime, status: int) -> CollectionRun:
    return CollectionRun(
        run_id=f"run-{moment.timestamp()}-{status}",
        observed_at=moment,
        endpoint=current_odds_url(),
        requests_made=0 if status == 0 else 1,
        http_status=None if status == 0 else status,
        mode="before_window" if status == 0 else "window",
    )


def _portland_rows() -> list[ProspectiveObservation]:
    tip = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
    predicted = datetime(2026, 12, 4, 2, 44, 50, tzinfo=timezone.utc)
    shared = {
        "official_game_id": "0022600340",
        "league_date": "2026-12-03",
        "home_id": "por",
        "away_id": "uta",
        "tipoff": tip,
    }
    rows = [
        ProspectiveObservation(
            observation_id="model",
            kind="model",
            market_type="win",
            status="valid",
            window="inside",
            comparable=True,
            observed_at=predicted,
            model_version=ELO_VERSION,
            home_probability=Decimal("0.88358307"),
            predicted_at=predicted,
            **shared,
        ),
        ProspectiveObservation(
            observation_id="consensus",
            kind="consensus",
            market_type="h2h",
            status="valid",
            window="inside",
            comparable=True,
            observed_at=predicted,
            home_no_vig=Decimal("0.77617368"),
            away_no_vig=Decimal("0.22382632"),
            **shared,
        ),
    ]
    for index in range(9):
        rows.append(ProspectiveObservation(
            observation_id=f"book-{index}",
            kind="sportsbook",
            market_type="h2h",
            status="valid",
            window="inside",
            comparable=True,
            observed_at=predicted,
            bookmaker=f"book{index}",
            home_american=-400,
            away_american=320,
            bookmaker_updated_at=predicted - timedelta(seconds=index + 1),
            **shared,
        ))
    rows.append(ProspectiveObservation(
        observation_id="kalshi-por",
        kind="kalshi",
        market_type="h2h",
        status="valid",
        window="inside",
        comparable=False,
        observed_at=predicted,
        ticker="KXNBAGAME-26DEC03UTAPOR-POR",
        yes_ask=Decimal("0.7900"),
        last_trade_yes=Decimal("0.7900"),
        **shared,
    ))
    rows.append(ProspectiveObservation(
        observation_id="kalshi-uta",
        kind="kalshi",
        market_type="h2h",
        status="outside_window",
        window="before_window",
        comparable=False,
        observed_at=predicted - timedelta(hours=6),
        ticker="KXNBAGAME-26DEC03UTAPOR-UTA",
        yes_ask=Decimal("0.2200"),
        last_trade_yes=Decimal("0.2100"),
        **shared,
    ))
    return rows
