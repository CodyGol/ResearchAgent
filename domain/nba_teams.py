"""Closed NBA team registry. Identity is the official tricode or official name.

Whitespace and case folding are normalization. A partial name, nickname, or
edit-distance match is not a team.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class NbaTeam(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    team_id: str
    tricode: str
    official_name: str
    nba_team_id: str


def _row(team_id: str, tricode: str, official_name: str, nba_team_id: str) -> NbaTeam:
    return NbaTeam(
        team_id=team_id,
        tricode=tricode,
        official_name=official_name,
        nba_team_id=nba_team_id,
    )


NBA_TEAMS: tuple[NbaTeam, ...] = (
    _row("atl", "ATL", "Atlanta Hawks", "1610612737"),
    _row("bos", "BOS", "Boston Celtics", "1610612738"),
    _row("bkn", "BKN", "Brooklyn Nets", "1610612751"),
    _row("cha", "CHA", "Charlotte Hornets", "1610612766"),
    _row("chi", "CHI", "Chicago Bulls", "1610612741"),
    _row("cle", "CLE", "Cleveland Cavaliers", "1610612739"),
    _row("dal", "DAL", "Dallas Mavericks", "1610612742"),
    _row("den", "DEN", "Denver Nuggets", "1610612743"),
    _row("det", "DET", "Detroit Pistons", "1610612765"),
    _row("gsw", "GSW", "Golden State Warriors", "1610612744"),
    _row("hou", "HOU", "Houston Rockets", "1610612745"),
    _row("ind", "IND", "Indiana Pacers", "1610612754"),
    _row("lac", "LAC", "Los Angeles Clippers", "1610612746"),
    _row("lal", "LAL", "Los Angeles Lakers", "1610612747"),
    _row("mem", "MEM", "Memphis Grizzlies", "1610612763"),
    _row("mia", "MIA", "Miami Heat", "1610612748"),
    _row("mil", "MIL", "Milwaukee Bucks", "1610612749"),
    _row("min", "MIN", "Minnesota Timberwolves", "1610612750"),
    _row("nop", "NOP", "New Orleans Pelicans", "1610612740"),
    _row("nyk", "NYK", "New York Knicks", "1610612752"),
    _row("okc", "OKC", "Oklahoma City Thunder", "1610612760"),
    _row("orl", "ORL", "Orlando Magic", "1610612753"),
    _row("phi", "PHI", "Philadelphia 76ers", "1610612755"),
    _row("phx", "PHX", "Phoenix Suns", "1610612756"),
    _row("por", "POR", "Portland Trail Blazers", "1610612757"),
    _row("sac", "SAC", "Sacramento Kings", "1610612758"),
    _row("sas", "SAS", "San Antonio Spurs", "1610612759"),
    _row("tor", "TOR", "Toronto Raptors", "1610612761"),
    _row("uta", "UTA", "Utah Jazz", "1610612762"),
    _row("was", "WAS", "Washington Wizards", "1610612764"),
)

_BY_TRICODE = {team.tricode: team for team in NBA_TEAMS}
_BY_NAME = {" ".join(team.official_name.casefold().split()): team for team in NBA_TEAMS}

# Home-city coordinates in decimal degrees. This is arena-city geography, not a game statistic.
HOME_CITY_LATLON: dict[str, tuple[float, float]] = {
    "atl": (33.76, -84.39),
    "bos": (42.36, -71.06),
    "bkn": (40.68, -73.97),
    "cha": (35.23, -80.84),
    "chi": (41.88, -87.63),
    "cle": (41.50, -81.69),
    "dal": (32.79, -96.81),
    "den": (39.75, -105.01),
    "det": (42.34, -83.06),
    "gsw": (37.77, -122.39),
    "hou": (29.75, -95.36),
    "ind": (39.76, -86.16),
    "lac": (34.04, -118.27),
    "lal": (34.04, -118.27),
    "mem": (35.14, -90.05),
    "mia": (25.78, -80.19),
    "mil": (43.04, -87.92),
    "min": (44.98, -93.28),
    "nop": (29.95, -90.08),
    "nyk": (40.75, -73.99),
    "okc": (35.46, -97.52),
    "orl": (28.54, -81.38),
    "phi": (39.90, -75.17),
    "phx": (33.45, -112.07),
    "por": (45.53, -122.67),
    "sac": (38.58, -121.50),
    "sas": (29.43, -98.44),
    "tor": (43.64, -79.38),
    "uta": (40.77, -111.90),
    "was": (38.90, -77.02),
}


def team_by_tricode(value: str) -> NbaTeam | None:
    """Return the team for an exact tricode. Nicknames do not match."""

    return _BY_TRICODE.get(value.strip().upper())


def team_by_official_name(value: str) -> NbaTeam | None:
    """Return the team for an exact official name. Partial names do not match."""

    return _BY_NAME.get(" ".join(value.casefold().split()))
