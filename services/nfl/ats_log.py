"""2026 NFL regular-season ATS logs. Weeks 1–18 only; preseason and the prior season stay out."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter

from services.nba.ats_log import HistoryOut, LeagueSpec, ScreenerOut, read_league_screener, team_history
from services.nfl.team_state import TEAMRANKINGS_NAMES

router = APIRouter(tags=["ats"])

# Thursday of Week 1 through the Monday after Week 18. Wild-card weekend is the following Saturday.
NFL_SEASON_START = date(2026, 9, 9)
NFL_SEASON_END = date(2027, 1, 11)
RESULTS_URL = "https://www.teamrankings.com/nfl/team/{slug}/ats-results"
SCHEDULE_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{team_id}/schedule"

SLUGS = {
    "ARI": "arizona-cardinals",
    "ATL": "atlanta-falcons",
    "BAL": "baltimore-ravens",
    "BUF": "buffalo-bills",
    "CAR": "carolina-panthers",
    "CHI": "chicago-bears",
    "CIN": "cincinnati-bengals",
    "CLE": "cleveland-browns",
    "DAL": "dallas-cowboys",
    "DEN": "denver-broncos",
    "DET": "detroit-lions",
    "GB": "green-bay-packers",
    "HOU": "houston-texans",
    "IND": "indianapolis-colts",
    "JAX": "jacksonville-jaguars",
    "KC": "kansas-city-chiefs",
    "LAC": "los-angeles-chargers",
    "LAR": "los-angeles-rams",
    "LV": "las-vegas-raiders",
    "MIA": "miami-dolphins",
    "MIN": "minnesota-vikings",
    "NE": "new-england-patriots",
    "NO": "new-orleans-saints",
    "NYG": "new-york-giants",
    "NYJ": "new-york-jets",
    "PHI": "philadelphia-eagles",
    "PIT": "pittsburgh-steelers",
    "SF": "san-francisco-49ers",
    "SEA": "seattle-seahawks",
    "TB": "tampa-bay-buccaneers",
    "TEN": "tennessee-titans",
    "WSH": "washington-commanders",
}


def _season_year() -> int:
    return 2026


def _abbr(value: str) -> str:
    return str(value or "").strip().upper()


NFL = LeagueSpec(
    key="nfl",
    table="nfl_team_state",
    slugs=SLUGS,
    names=TEAMRANKINGS_NAMES,
    season_start=NFL_SEASON_START,
    season_end=NFL_SEASON_END,
    results_url=RESULTS_URL,
    schedule_url=SCHEDULE_URL,
    season_year=_season_year,
    canonicalize=_abbr,
    tonight=False,
)


@router.get("/nfl/screener")
def read_screener() -> ScreenerOut:
    return read_league_screener(NFL)


@router.get("/nfl/team/{abbr}/history")
def read_team_history(abbr: str) -> HistoryOut:
    return team_history(abbr, NFL)
