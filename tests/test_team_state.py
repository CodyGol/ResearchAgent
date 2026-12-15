"""Team-state tags and ATS math. No network and no database."""

from datetime import datetime, timezone

from services.nba.team_state import (
    _club,
    _spread_overall,
    ats_rates,
    blocks_buy_low,
    public_state,
    season_end_year,
    state_tag,
)


def _entry() -> dict:
    return {
        "team": {"id": "15", "abbreviation": "mil", "displayName": "Milwaukee Bucks"},
        "stats": [
            {"name": "wins", "value": 5},
            {"name": "losses", "value": 22},
            {"name": "winPercent", "value": 0.18518518},
            {"name": "differential", "value": -10.6},
            {"name": "pointDifferential", "value": -287},
            {"name": "streak", "displayValue": "L4", "value": -4},
            {"name": "Last Ten Games", "displayValue": "4-6", "value": None},
        ],
    }


def test_standings_entry_uses_the_per_game_differential() -> None:
    club = _club(_entry())
    assert club is not None
    assert club["team_abbr"] == "MIL"
    assert club["espn_team_id"] == "15"
    assert club["wins"] == 5
    assert club["win_pct"] == 0.18518518
    assert club["point_diff"] == -10.6
    assert club["streak"] == "L4"
    assert club["l10_wins"] == 4
    assert club["l10_losses"] == 6


def test_spread_overall_is_the_ats_record() -> None:
    payload = {
        "items": [
            {"type": "moneyLineOverall", "stats": [{"type": "win", "value": 59}, {"type": "loss", "value": 27}, {"type": "push", "value": 0}]},
            {"type": "spreadOverall", "stats": [{"type": "win", "value": 44}, {"type": "loss", "value": 36}, {"type": "push", "value": 6}]},
        ]
    }
    assert _spread_overall(payload) == (44, 36, 6)
    assert _spread_overall({"items": []}) is None
    assert _spread_overall({}) is None


def test_ats_roi_is_flat_minus_110_and_ignores_pushes() -> None:
    win_pct, roi = ats_rates(14, 10)
    assert win_pct == round((14 / 24) * 100.0, 1)
    assert roi == round(((14 * (100.0 / 110.0) - 10) / 24) * 100.0, 1)
    assert ats_rates(0, 0) == (None, None)


def test_state_tag_priority() -> None:
    paper = dict(win_pct=0.62, point_diff=0.4, ats_roi_pct=12.0, l10_wins=8, streak="W6")
    assert state_tag(**paper) == "PAPER_TIGER"
    assert state_tag(win_pct=0.62, point_diff=6.0, ats_roi_pct=-10.0, l10_wins=4, streak="W1") == "PAPER_TIGER"
    assert state_tag(win_pct=0.62, point_diff=6.0, ats_roi_pct=-9.9, l10_wins=7, streak=None) == "SURGING"
    assert state_tag(win_pct=0.40, point_diff=-4.0, ats_roi_pct=None, l10_wins=5, streak="W4") == "SURGING"
    assert state_tag(win_pct=0.40, point_diff=-4.0, ats_roi_pct=None, l10_wins=5, streak="L3") == "SLUMPING"
    assert state_tag(win_pct=0.40, point_diff=-4.0, ats_roi_pct=None, l10_wins=3, streak="W2") == "SLUMPING"
    assert state_tag(win_pct=0.50, point_diff=2.0, ats_roi_pct=1.0, l10_wins=4, streak="W2") == "STEADY"
    assert state_tag(win_pct=None, point_diff=None, ats_roi_pct=None, l10_wins=None, streak=None) == "STEADY"
    assert state_tag(win_pct=0.58, point_diff=1.0, ats_roi_pct=None, l10_wins=8, streak="W5") == "PAPER_TIGER"


def test_public_state_formats_the_card_slice() -> None:
    view = public_state(
        {
            "state_tag": "SURGING",
            "streak": "W4",
            "l10_wins": 7,
            "l10_losses": 3,
            "ats_wins": 14,
            "ats_losses": 10,
            "ats_pushes": 0,
            "ats_roi_pct": 11.2,
            "point_diff": 4.5,
        }
    )
    assert view == {
        "state_tag": "SURGING",
        "streak": "W4",
        "l10": "7-3",
        "ats_record": "14-10",
        "ats_roi_pct": 11.2,
        "point_diff": 4.5,
    }
    pushed = public_state(
        {
            "state_tag": "STEADY",
            "streak": "",
            "l10_wins": 5,
            "l10_losses": 5,
            "ats_wins": 11,
            "ats_losses": 15,
            "ats_pushes": 1,
            "ats_roi_pct": None,
            "point_diff": None,
        }
    )
    assert pushed is not None
    assert pushed["ats_record"] == "11-15-1"
    assert public_state(None) is None


def test_caution_tags_and_season_year() -> None:
    assert blocks_buy_low("PAPER_TIGER") is True
    assert blocks_buy_low("SLUMPING") is True
    assert blocks_buy_low("SURGING") is False
    assert blocks_buy_low(None) is False
    moment = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert season_end_year(moment, {"season": {"year": 2027}}) == 2027
    assert season_end_year(moment, {}) == 2027
    assert season_end_year(datetime(2027, 3, 1, tzinfo=timezone.utc), {}) == 2027
