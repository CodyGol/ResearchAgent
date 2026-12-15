"""Team-state tags and ATS math. No network and no database."""

from datetime import datetime, timezone

from services.nba.team_state import (
    _club,
    _row,
    ats_rates,
    blocks_buy_low,
    canonical_tricode,
    flat_book,
    leaderboard_row,
    lookup_state,
    parse_ats_trends,
    public_state,
    season_end_year,
    season_range_token,
    selected_ats_range,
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


TABLE = """
<option value="yearly_2025_2026">2025-2026</option>
<option value="yearly_2026_2027" SELECTED>2026-2027</option>
<table class="tr-table datatable">
<tr><th>Team</th><th>ATS Record</th><th>Cover %</th><th>MOV</th><th>ATS +/-</th></tr>
<tr><td><a href="/nba/team/oklahoma-city-thunder">Okla City</a></td><td>11-15-1</td><td>42.3%</td><td>-1.2</td><td>-3.4</td></tr>
<tr><td>LA Lakers</td><td>15-9-0</td><td>62.5%</td><td>5.4</td><td>+1.0</td></tr>
<tr><td>LA Clippers</td><td>14-10-0</td><td>58.3%</td><td>2.0</td><td>+0.4</td></tr>
<tr><td>New York</td><td>10-12-0</td><td>45.5%</td><td>1.0</td><td>-0.5</td></tr>
<tr><td>New Orleans</td><td>12-11-0</td><td>52.2%</td><td>0.4</td><td>+0.2</td></tr>
<tr><td>Golden State</td><td>13-12-1</td><td>52.0%</td><td>3.1</td><td>+1.8</td></tr>
<tr><td>San Antonio</td><td>16-8-0</td><td>66.7%</td><td>6.0</td><td>+4.2</td></tr>
<tr><td>Seattle</td><td>1-1-0</td><td>50%</td><td>0</td><td>0.0</td></tr>
</table>
"""


def test_teamrankings_table_maps_the_current_season() -> None:
    assert selected_ats_range(TABLE) == "yearly_2026_2027"
    assert season_range_token(2027) == "yearly_2026_2027"
    assert selected_ats_range('<option value="yearly_2025_2026" selected>2025-2026</option>') == "yearly_2025_2026"
    parsed = parse_ats_trends(TABLE)
    assert set(parsed) == {"OKC", "LAL", "LAC", "NYK", "NOP", "GSW", "SAS"}
    assert parsed["OKC"] == {"ats_wins": 11, "ats_losses": 15, "ats_pushes": 1, "ats_margin": -3.4}
    assert parsed["LAL"]["ats_margin"] == 1.0
    assert parsed["GSW"]["ats_wins"] == 13
    assert canonical_tricode("GS") == "GSW"
    assert canonical_tricode("NY") == "NYK"
    assert canonical_tricode("UTAH") == "UTA"
    assert lookup_state({"GSW": {"state_tag": "SURGING"}}, "GS") == {"state_tag": "SURGING"}


def test_ats_roi_is_flat_minus_110_and_ignores_pushes() -> None:
    win_pct, roi = ats_rates(14, 10)
    assert win_pct == round((14 / 24) * 100.0, 1)
    assert roi == round(((14 * (100.0 / 110.0) - 10) / 24) * 100.0, 1)
    assert ats_rates(0, 0) == (None, None)
    book = flat_book(14, 10)
    fade_net = (10 * (100.0 / 110.0)) - 14
    assert book["fade_net_units"] == round(fade_net, 2)
    assert book["fade_roi_pct"] == round((fade_net / 24) * 100.0, 1)
    assert book["back_net_units"] == round((14 * (100.0 / 110.0)) - 10, 2)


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


def test_leaderboard_row_recomputes_fade_from_the_record() -> None:
    club = _club(_entry())
    assert club is not None
    stored = _row(club, {"ats_wins": 11, "ats_losses": 15, "ats_pushes": 1, "ats_margin": -3.4}, NOW)
    assert stored["ats_margin"] == -3.4
    view = leaderboard_row(stored)
    assert view["team_abbr"] == "MIL"
    assert view["ats_pushes"] == 1
    assert view["fade_roi_pct"] == flat_book(11, 15)["fade_roi_pct"]
    assert view["back_net_units"] == flat_book(11, 15)["back_net_units"]
    assert view["ats_margin"] == -3.4


NOW = datetime(2026, 12, 14, 20, tzinfo=timezone.utc)


def test_caution_tags_and_season_year() -> None:
    assert blocks_buy_low("PAPER_TIGER") is True
    assert blocks_buy_low("SLUMPING") is True
    assert blocks_buy_low("SURGING") is False
    assert blocks_buy_low(None) is False
    moment = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert season_end_year(moment, {"season": {"year": 2027}}) == 2027
    assert season_end_year(moment, {}) == 2027
    assert season_end_year(datetime(2027, 3, 1, tzinfo=timezone.utc), {}) == 2027
