"""Signal receipts. No database. The 48-hour read uses these shapes."""

from services.nba.radar_signals import format_trigger_clock, outcome, receipt_stamp, signal_view


def _game() -> dict:
    return {
        "away_team": "DAL",
        "home_team": "BOS",
        "away_score": 118,
        "home_score": 109,
        "period": 4,
        "clock": "0:00",
        "game_status": 3,
        "pregame_favorite": "DAL",
        "pregame_spread": -7.5,
    }


def test_stamp_names_the_favorite_and_the_score_at_the_fire() -> None:
    live = {**_game(), "away_score": 28, "home_score": 40, "period": 1, "clock": "PT04M12.00S", "game_status": 2}
    stamp = receipt_stamp(live, "BUY_LOW_FAV", "DAL -7.5 down 12")
    assert stamp["team_abbr"] == "DAL"
    assert stamp["opponent_abbr"] == "BOS"
    assert stamp["trigger_away_score"] == 28
    assert stamp["trigger_home_score"] == 40
    assert format_trigger_clock(stamp["trigger_period"], stamp["trigger_clock"]) == "Q1 4:12"


def test_final_receipt_covers_wins_or_loses_against_the_stamped_spread() -> None:
    alert = {
        "id": 7,
        "game_id": "401",
        "rule_type": "BUY_LOW_FAV",
        "headline": "DAL -7.5 down 10",
        "created_at": "2026-12-15T02:18:00+00:00",
        **receipt_stamp({**_game(), "away_score": 32, "home_score": 42, "period": 1, "clock": "4:12", "game_status": 2}, "BUY_LOW_FAV", "DAL -7.5 down 10"),
    }
    covered = signal_view(alert, _game(), None, {"state_tag": "SURGING", "ats_roi_pct": 11.4})
    assert covered["trigger_score"] == "Down 10"
    assert covered["trigger_clock"] == "Q1 4:12"
    assert covered["current_score"] == "DAL 118 – 109"
    assert covered["pregame_spread"] == -7.5
    assert covered["outcome"] == "COVERED"
    assert covered["state_tag"] == "SURGING"
    assert covered["ats_roi_pct"] == 11.4

    won = signal_view(alert, {**_game(), "away_score": 110, "home_score": 104}, None, None)
    assert won["outcome"] == "WON"
    lost = signal_view(alert, {**_game(), "away_score": 100, "home_score": 112}, None, None)
    assert lost["outcome"] == "LOST"
    push_alert = {**alert, "pregame_spread": -7.0}
    push = signal_view(push_alert, {**_game(), "pregame_spread": -7.0, "away_score": 110, "home_score": 103}, None, None)
    assert push["pregame_spread"] == -7.0
    assert push["outcome"] == "PUSH"


def test_underdog_run_uses_the_flipped_number_and_the_last_snapshot() -> None:
    alert = {
        "id": 8,
        "game_id": "402",
        "rule_type": "SCORING_RUN",
        "headline": "BOS 12-2 run",
        "created_at": "2026-12-14T20:00:00+00:00",
        "team_abbr": "BOS",
        "opponent_abbr": "DAL",
        "pregame_favorite": "DAL",
        "pregame_spread": -7.5,
        "away_team": "DAL",
        "home_team": "BOS",
        "trigger_away_score": 40,
        "trigger_home_score": 28,
        "trigger_period": 2,
        "trigger_clock": "PT05M42.00S",
    }
    view = signal_view(alert, None, {"away_score": 100, "home_score": 106}, {"state_tag": "STEADY", "ats_roi_pct": -2.0})
    assert view["pregame_spread"] == 7.5
    assert view["trigger_score"] == "12-2"
    assert view["trigger_clock"] == "Q2 5:42"
    assert view["current_score"] == "BOS 106 – 100"
    alone = signal_view(alert, None, None, None)
    assert alone["team_abbr"] == "BOS"
    assert alone["pregame_spread"] == 7.5
    assert alone["current_score"] is None
    assert alone["game_status"] is None
    assert alone["outcome"] is None
    assert view["game_status"] == 3
    assert view["outcome"] == "COVERED"
    assert outcome(100, 110, 7.5, 3) == "LOST"
    assert outcome(110, 100, None, 3) == "WON"
    assert outcome(28, 40, -7.5, 2) is None
