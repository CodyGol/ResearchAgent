"""Pure radar rules. No network and no database."""

from datetime import datetime, timedelta, timezone

from services.nba.radar import (
    RadarAlertOut,
    RadarGameOut,
    _apply_summary,
    _board_sort,
    _event_game,
    _frozen_line,
    _game_write_row,
    _snapshot_row,
    _spread_from_odds,
    _summary_stats,
    secret_matches,
    snapshot_box_fields,
)
from services.nba.radar_rules import (
    BUY_LOW_FAV,
    SCORING_RUN,
    ScoreSnapshot,
    buy_low_favorite,
    cooldown_blocks,
    pick_run_baseline,
    scoring_run,
)

NOW = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)


def _buy(**overrides: object):
    payload = {
        "period": 2,
        "pregame_spread": -7.5,
        "pregame_favorite": "BOS",
        "away_team": "TOR",
        "home_team": "BOS",
        "away_score": 40,
        "home_score": 28,
    }
    payload.update(overrides)
    return buy_low_favorite(**payload)  # type: ignore[arg-type]


def test_buy_low_fav_triggers_in_the_first_half_when_a_real_favorite_is_down_10() -> None:
    first = _buy(period=1, pregame_spread=-5.5, away_score=30, home_score=20)
    second = _buy(period=2)

    assert first is not None and first.rule_type == BUY_LOW_FAV
    assert second is not None and "down 12" in second.headline
    assert "Q2" in second.context_line


def test_buy_low_fav_does_not_trigger_after_halftime_or_on_a_short_deficit() -> None:
    assert _buy(period=3) is None
    assert _buy(period=4) is None
    assert _buy(period=2, away_score=37, home_score=28) is None  # down 9
    assert _buy(period=1, pregame_spread=-5.0) is None
    assert _buy(period=2, pregame_favorite="NYK") is None


def test_buy_low_fav_triggers_when_the_away_favorite_trails() -> None:
    alert = _buy(pregame_favorite="TOR", away_team="TOR", home_team="BOS", away_score=20, home_score=31)

    assert alert is not None
    assert alert.headline.startswith("TOR ")


def test_scoring_run_triggers_on_10_0_and_12_2_and_not_on_8_4() -> None:
    unanswered = scoring_run(
        away_team="TOR", home_team="BOS", away_score=30, home_score=20, then_away=20, then_home=20
    )
    answered = scoring_run(
        away_team="TOR", home_team="BOS", away_score=32, home_score=22, then_away=20, then_home=20
    )
    noise = scoring_run(
        away_team="TOR", home_team="BOS", away_score=28, home_score=24, then_away=20, then_home=20
    )

    assert unanswered.alert is not None and unanswered.alert.rule_type == SCORING_RUN
    assert unanswered.current_run_text == "TOR 10-0"
    assert answered.alert is not None and answered.current_run_text == "TOR 12-2"
    assert noise.alert is None and noise.current_run_text == ""


def test_scoring_run_text_starts_at_an_8_point_swing_without_alerting() -> None:
    quiet = scoring_run(
        away_team="TOR", home_team="BOS", away_score=29, home_score=20, then_away=20, then_home=20
    )
    allowed_too_many = scoring_run(
        away_team="TOR", home_team="BOS", away_score=34, home_score=24, then_away=20, then_home=20
    )

    assert quiet.alert is None and quiet.current_run_text == "TOR 9-0"
    assert allowed_too_many.alert is None and allowed_too_many.current_run_text == "TOR 14-4"


def test_cooldown_blocks_until_the_alert_expires() -> None:
    assert cooldown_blocks(NOW + timedelta(minutes=10), NOW) is True
    assert cooldown_blocks(NOW, NOW) is False
    assert cooldown_blocks(NOW - timedelta(seconds=1), NOW) is False
    assert cooldown_blocks(None, NOW) is False


def test_run_baseline_is_the_snapshot_closest_to_three_and_a_half_minutes() -> None:
    def snap(seconds_ago: float, away: int) -> ScoreSnapshot:
        return ScoreSnapshot(captured_at=NOW - timedelta(seconds=seconds_ago), away_score=away, home_score=0)

    chosen = pick_run_baseline([snap(120, 1), snap(200, 2), snap(230, 3), snap(400, 4)], NOW)
    tie = pick_run_baseline([snap(180, 1), snap(240, 2)], NOW)

    assert chosen is not None and chosen.away_score == 2
    assert tie is not None and tie.away_score == 1  # equal distance from 210s; the newer one wins
    assert pick_run_baseline([snap(120, 1)], NOW) is None


def test_a_saved_pregame_line_is_not_replaced_once_the_game_is_live() -> None:
    saved = {"pregame_favorite": "BOS", "pregame_spread": -7.5}

    assert _frozen_line(saved, ("TOR", -9.0), status=2) == ("BOS", -7.5)
    assert _frozen_line(saved, ("TOR", -9.0), status=1) == ("BOS", -7.5)
    assert _frozen_line(None, ("BOS", -7.5), status=1) == ("BOS", -7.5)
    assert _frozen_line(None, ("BOS", -7.5), status=2) == (None, None)


def test_spread_from_odds_uses_the_favorite_and_stores_a_negative_number() -> None:
    home_fav = {
        "spread": -7.5,
        "details": "BOS -7.5",
        "homeTeamOdds": {"favorite": True, "team": {"abbreviation": "BOS"}},
        "awayTeamOdds": {"favorite": False, "team": {"abbreviation": "WSH"}},
    }
    away_fav = {
        "spread": 8.5,
        "details": "MIA -8.5",
        "homeTeamOdds": {"favorite": False, "team": {"abbreviation": "CHI"}},
        "awayTeamOdds": {"favorite": True, "team": {"abbreviation": "MIA"}},
    }

    assert _spread_from_odds(home_fav) == ("BOS", -7.5)
    assert _spread_from_odds(away_fav) == ("MIA", -8.5)
    assert _spread_from_odds({"spread": 0, "homeTeamOdds": {"favorite": True, "team": {"abbreviation": "BOS"}}}) is None
    assert _spread_from_odds(None) is None


def test_event_game_maps_espn_status_teams_clock_and_spread() -> None:
    event = {
        "id": "401910107",
        "status": {"displayClock": "0:00", "period": 0, "type": {"state": "pre"}},
        "competitions": [
            {
                "competitors": [
                    {"homeAway": "home", "score": "0", "team": {"abbreviation": "bos"}},
                    {
                        "homeAway": "away",
                        "score": "",
                        "team": {"abbreviation": "wsh"},
                        "statistics": [
                            {"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "14-32"},
                            {"name": "freeThrowsMade-freeThrowsAttempted", "displayValue": "8-10"},
                        ],
                    },
                ],
                "odds": [
                    {
                        "spread": -7.5,
                        "homeTeamOdds": {"favorite": True, "team": {"abbreviation": "BOS"}},
                        "awayTeamOdds": {"favorite": False, "team": {"abbreviation": "WSH"}},
                    }
                ],
            }
        ],
    }
    live = {
        "id": "401910104",
        "status": {"displayClock": "7:51", "period": 1, "type": {"state": "in"}},
        "competitions": [
            {
                "competitors": [
                    {"homeAway": "away", "score": "8", "team": {"abbreviation": "TOR"}},
                    {"homeAway": "home", "score": "7", "team": {"abbreviation": "CHA"}},
                ]
            }
        ],
    }

    scheduled = _event_game(event)
    assert scheduled is not None
    assert scheduled["gameStatus"] == 1
    assert scheduled["awayTeam"]["teamTricode"] == "WSH"
    assert scheduled["homeTeam"]["score"] == 0
    assert scheduled["spreadLine"] == ("BOS", -7.5)
    assert scheduled["awayFg"] == "14-32"
    assert scheduled["awayFt"] == "8-10"
    assert scheduled["homeFg"] == ""
    assert _event_game(live)["gameStatus"] == 2
    assert _event_game(live)["gameClock"] == "7:51"
    assert _event_game(live)["period"] == 1
    assert _event_game({**live, "status": {"type": {"state": "post"}, "period": 4, "displayClock": "0:00"}})["gameStatus"] == 3
    assert _event_game({"id": "1", "status": {"type": {"state": "delayed"}}}) is None


def test_summary_stats_and_a_failed_summary_keep_the_scoreboard_clock() -> None:
    teams = [
        {
            "homeAway": "away",
            "statistics": [
                {"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "14-32"},
                {"name": "freeThrowsMade-freeThrowsAttempted", "displayValue": "8-10"},
                {"name": "threePointFieldGoalsMade-threePointFieldGoalsAttempted", "displayValue": "8-14"},
                {"name": "threePointFieldGoalPct", "displayValue": "57.1"},
                {"name": "turnovers", "displayValue": "6"},
            ],
        },
        {
            "homeAway": "home",
            "statistics": [
                {"name": "threePointFieldGoalsMade-threePointFieldGoalsAttempted", "displayValue": "3-17"},
                {"name": "threePointFieldGoalPct", "displayValue": "17.6"},
                {"name": "turnovers", "displayValue": "4"},
            ],
        },
    ]
    row = {
        "away_score": 40,
        "home_score": 28,
        "period": 2,
        "clock": "5:42",
        "game_status": 2,
        "away_3pt": "",
        "home_3pt": "",
        "away_to": 0,
        "home_to": 0,
        "home_fg": "9-20",
        "home_ft": "1-2",
    }

    summary = _summary_stats(teams)
    assert summary is not None
    applied = _apply_summary(row, summary)
    assert applied["away_3pt"] == "8/14 (57%)"
    assert applied["home_3pt"] == "3/17 (18%)"
    assert applied["away_fg"] == "14-32"
    assert applied["away_ft"] == "8-10"
    assert applied["home_fg"] == "9-20"
    assert applied["home_ft"] == "1-2"
    assert applied["away_to"] == 6
    assert applied["clock"] == "5:42"
    assert applied["away_score"] == 40
    assert _summary_stats([]) is None


def _game(game_id: str, status: int, alert: bool) -> RadarGameOut:
    return RadarGameOut(
        game_id=game_id,
        away_team="TOR",
        home_team="BOS",
        away_score=0,
        home_score=0,
        period=0,
        clock="",
        game_status=status,
        pregame_favorite=None,
        pregame_spread=None,
        away_3pt="",
        home_3pt="",
        away_to=0,
        home_to=0,
        current_run_text="",
        updated_at=None,
        alerts=[
            RadarAlertOut(
                rule_type="BUY_LOW_FAV",
                headline="down",
                context_line="trailing",
                created_at="2026-12-14T20:00:00+00:00",
                expires_at="2026-12-14T20:10:00+00:00",
            )
        ]
        if alert
        else [],
    )


def test_board_sort_pins_alerts_then_live_then_scheduled_then_final() -> None:
    ordered = sorted(
        [_game("final", 3, False), _game("scheduled", 1, False), _game("live", 2, False), _game("alert", 3, True)],
        key=_board_sort,
    )

    assert [game.game_id for game in ordered] == ["alert", "live", "scheduled", "final"]


def test_open_ask_locks_pregame_and_the_snapshot_keeps_it() -> None:
    quote = {
        "kalshi_home_ask": 64,
        "kalshi_away_ask": 37,
        "kalshi_home_bid": 60,
        "kalshi_volume": 30,
        "kalshi_open_interest": 150,
    }
    moment = datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)
    first = _game_write_row({"game_id": "1", "game_status": 1, "away_fg": "", "home_fg": "14-32"}, quote, None)
    assert first["kalshi_open_home_ask"] == 64
    assert first["kalshi_open_away_ask"] == 37
    assert first["kalshi_open_interest"] == 150
    assert first["home_fg"] == "14-32"
    assert "away_fg" not in first

    saved = {"kalshi_open_home_ask": 64, "kalshi_open_away_ask": 37}
    moved = {"kalshi_home_ask": 80, "kalshi_away_ask": 20, "kalshi_open_interest": None}
    second = _game_write_row({"game_id": "1", "game_status": 1, "home_fg": "14-32"}, moved, saved)
    assert second["kalshi_open_home_ask"] == 64
    assert second["kalshi_open_away_ask"] == 37
    assert "kalshi_open_interest" not in second

    live = _game_write_row({"game_id": "1", "game_status": 2}, quote, None)
    assert "kalshi_open_home_ask" not in live
    kept = _game_write_row({"game_id": "1", "game_status": 2}, quote, saved)
    assert kept["kalshi_open_home_ask"] == 64

    snap = _snapshot_row(
        {"game_id": "1", "away_score": 10, "home_score": 12, "period": 1, "clock": "8:00", "game_status": 2, "away_fg": "14-32", "home_ft": "8-10"},
        moment,
        quote,
        saved,
    )
    assert snap["kalshi_open_home_ask"] == 64
    assert snap["kalshi_open_away_ask"] == 37
    assert snap["kalshi_open_interest"] == 150
    assert snap["kalshi_home_ask"] == 64
    assert snap["away_fg"] == "14-32"
    assert snap["home_ft"] == "8-10"
    assert "kalshi_open_interest" not in _snapshot_row(
        {"game_id": "1", "away_score": 0, "home_score": 0, "period": 0, "clock": "", "game_status": 2},
        moment,
        {"kalshi_home_ask": 64, "kalshi_open_interest": None},
        None,
    )


def test_buy_low_skips_a_paper_tiger_or_a_slump() -> None:
    assert _buy(favorite_state="PAPER_TIGER") is None
    assert _buy(favorite_state="SLUMPING") is None
    assert _buy(favorite_state="slumping") is None
    fired = _buy(favorite_state="SURGING")
    assert fired is not None and fired.rule_type == "BUY_LOW_FAV"
    assert _buy(favorite_state="STEADY") is not None
    assert _buy(favorite_state=None) is not None


def test_secret_matches_fails_closed() -> None:
    assert secret_matches("right", "right") is True
    assert secret_matches("wrong", "right") is False
    assert secret_matches(None, "right") is False
    assert secret_matches("right", "") is False


def test_box_fields_count_starters_on_court_and_format_threes() -> None:
    payload = {
        "game": {
            "homeTeam": {
                "players": [
                    {"starter": "1", "oncourt": "1"},
                    {"starter": "1", "oncourt": "0"},
                    {"starter": "0", "oncourt": "1"},
                    {"starter": "1", "oncourt": "1"},
                ],
                "statistics": {"threePointersMade": 6, "threePointersAttempted": 18},
            },
            "awayTeam": {
                "players": [
                    {"starter": "1", "oncourt": "1"},
                    {"starter": "1", "oncourt": "1"},
                    {"starter": "1", "oncourt": "1"},
                ],
                "statistics": {"threePointersMade": 2, "threePointersAttempted": 11},
            },
        }
    }
    assert snapshot_box_fields(payload) == {
        "home_starters_on_court": 2,
        "away_starters_on_court": 3,
        "home_3pt": "6-18",
        "away_3pt": "2-11",
    }


def test_malformed_box_fields_stay_null() -> None:
    assert snapshot_box_fields(None) == {
        "home_starters_on_court": None,
        "away_starters_on_court": None,
        "home_3pt": None,
        "away_3pt": None,
    }
    broken = {
        "game": {
            "homeTeam": {"players": [{"starter": "1"}], "statistics": {"threePointersMade": "x"}},
            "awayTeam": "bad",
        }
    }
    assert snapshot_box_fields(broken)["home_starters_on_court"] is None
    assert snapshot_box_fields(broken)["home_3pt"] is None
    assert snapshot_box_fields(broken)["away_starters_on_court"] is None
