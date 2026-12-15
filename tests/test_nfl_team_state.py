"""NFL team-state tags and the 2026 ATS table. No network and no database."""

from datetime import datetime, timezone

from services.nba.team_state import flat_book
from services.nfl.team_state import (
    _club,
    leaderboard_row,
    nfl_season_year,
    parse_ats_trends,
    selected_ats_year,
    state_tag,
)

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)

TABLE = """
<option value="yearly_2025">2025</option>
<option value="yearly_2026" SELECTED>2026</option>
<table class="tr-table datatable">
<tr><th>Team</th><th>ATS Record</th><th>Cover %</th><th>MOV</th><th>ATS +/-</th></tr>
<tr><td>San Francisco</td><td>10-3-0</td><td>76.9%</td><td>10.6</td><td>+6.4</td></tr>
<tr><td>LA Rams</td><td>8-6-0</td><td>57.1%</td><td>2.1</td><td>+0.8</td></tr>
<tr><td>LA Chargers</td><td>4-9-0</td><td>30.8%</td><td>-8.3</td><td>-4.1</td></tr>
<tr><td>NY Giants</td><td>7-6-1</td><td>53.8%</td><td>0.2</td><td>+0.4</td></tr>
<tr><td>NY Jets</td><td>6-7-0</td><td>46.2%</td><td>-1.0</td><td>-0.6</td></tr>
<tr><td>New England</td><td>9-4-0</td><td>69.2%</td><td>4.0</td><td>+2.2</td></tr>
<tr><td>New Orleans</td><td>5-8-0</td><td>38.5%</td><td>-3.0</td><td>-1.4</td></tr>
<tr><td>Green Bay</td><td>8-5-0</td><td>61.5%</td><td>3.3</td><td>+1.1</td></tr>
<tr><td>Las Vegas</td><td>3-10-0</td><td>23.1%</td><td>-6.0</td><td>-3.2</td></tr>
<tr><td>Tampa Bay</td><td>7-6-0</td><td>53.8%</td><td>1.0</td><td>+0.2</td></tr>
<tr><td>Kansas City</td><td>6-7-0</td><td>46.2%</td><td>-0.4</td><td>-0.9</td></tr>
<tr><td>Washington</td><td>9-4-0</td><td>69.2%</td><td>5.0</td><td>+3.1</td></tr>
<tr><td>Jacksonville</td><td>8-5-0</td><td>61.5%</td><td>2.4</td><td>+1.6</td></tr>
</table>
"""


def _entry() -> dict:
    return {
        "team": {"id": "25", "abbreviation": "SF", "displayName": "San Francisco 49ers"},
        "stats": [
            {"name": "wins", "value": 10},
            {"name": "losses", "value": 3},
            {"name": "ties", "value": 1},
            {"name": "winPercent", "value": 0.75},
            {"name": "pointDifferential", "value": 42},
            {"name": "streak", "displayValue": "W3", "value": 3},
        ],
    }


def test_standings_use_per_game_differential() -> None:
    club = _club(_entry())
    assert club is not None
    assert club["team_abbr"] == "SF"
    assert club["ties"] == 1
    assert club["point_diff"] == 42 / 14
    assert club["streak"] == "W3"
    assert club["win_pct"] == 0.75


def test_teamrankings_maps_the_2026_table() -> None:
    assert selected_ats_year(TABLE) == 2026
    assert selected_ats_year('<option value="yearly_2025" selected>2025</option>') == 2025
    parsed = parse_ats_trends(TABLE)
    assert parsed["SF"] == {"ats_wins": 10, "ats_losses": 3, "ats_pushes": 0, "ats_margin": 6.4}
    assert parsed["LAR"]["ats_wins"] == 8
    assert parsed["LAC"]["ats_margin"] == -4.1
    assert parsed["NYG"]["ats_pushes"] == 1
    assert parsed["NYJ"]["ats_losses"] == 7
    assert parsed["NE"]["ats_wins"] == 9
    assert parsed["NO"]["ats_wins"] == 5
    assert parsed["GB"]["ats_margin"] == 1.1
    assert parsed["LV"]["ats_wins"] == 3
    assert parsed["TB"]["ats_wins"] == 7
    assert parsed["KC"]["ats_losses"] == 7
    assert parsed["WSH"]["ats_margin"] == 3.1
    assert parsed["JAX"]["ats_wins"] == 8


def test_nfl_state_tag_thresholds() -> None:
    assert state_tag(win_pct=0.62, point_diff=0.4, ats_roi_pct=30.0, streak="W4") == "PAPER_TIGER"
    assert state_tag(win_pct=0.70, point_diff=8.0, ats_roi_pct=-15.0, streak="W1") == "PAPER_TIGER"
    assert state_tag(win_pct=0.40, point_diff=-2.0, ats_roi_pct=20.0, streak="L1") == "SURGING"
    assert state_tag(win_pct=0.40, point_diff=-2.0, ats_roi_pct=None, streak="W3") == "SURGING"
    assert state_tag(win_pct=0.40, point_diff=-2.0, ats_roi_pct=-25.0, streak="W1") == "SLUMPING"
    assert state_tag(win_pct=0.40, point_diff=-2.0, ats_roi_pct=None, streak="L3") == "SLUMPING"
    assert state_tag(win_pct=0.50, point_diff=3.0, ats_roi_pct=4.0, streak="W2") == "STEADY"


def test_leaderboard_reuses_the_nba_flat_book() -> None:
    view = leaderboard_row(
        {
            "team_abbr": "SF",
            "team_name": "San Francisco 49ers",
            "wins": 10,
            "losses": 3,
            "ties": 1,
            "win_pct": 0.75,
            "point_diff": 3.0,
            "streak": "W3",
            "ats_wins": 10,
            "ats_losses": 3,
            "ats_pushes": 0,
            "ats_margin": 6.4,
            "state_tag": "SURGING",
            "updated_at": NOW.isoformat(),
        }
    )
    book = flat_book(10, 3)
    assert view["ties"] == 1
    assert view["l10_wins"] is None
    assert view["ats_roi_pct"] == book["ats_roi_pct"]
    assert view["fade_roi_pct"] == book["fade_roi_pct"]
    assert view["back_net_units"] == book["back_net_units"]


def test_season_year_stays_2026_through_the_winter() -> None:
    assert nfl_season_year(NOW, {"season": {"year": 2026}}) == 2026
    assert nfl_season_year(datetime(2027, 1, 15, tzinfo=timezone.utc), None) == 2026
    assert nfl_season_year(datetime(2026, 9, 1, tzinfo=timezone.utc), None) == 2026
