"""Turn raw provider tables into the stored snapshot payloads. Pure: no network, no clock.

Team tables are ``LeagueDashTeamStats`` rows (``TEAM_ID`` and the Advanced, Four Factors, and Base columns).
Injury rows are the official report columns (``Game Date``, ``Team``, ``Player Name``, ``Current Status``,
``Reason``). A missing table, row, or number becomes ``None``. Nothing is estimated.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import datetime

from domain.nba_teams import NBA_TEAMS
from services.nba.matchup_models import (
    FourFactors,
    InjuredPlayer,
    InjuryPayload,
    InjuryStatus,
    RatingSet,
    TeamInjuryReport,
    TeamStats,
    TeamStatsPayload,
)

Row = Mapping[str, object]

#: Table names the fetcher fills. Each is a list of provider rows.
SEASON, LAST10, HOME, ROAD, FACTORS, BASE = "advanced_season", "advanced_last10", "advanced_home", "advanced_road", "four_factors", "base"

_BY_NBA_ID = {team.nba_team_id: team.team_id for team in NBA_TEAMS}
_BY_NAME = {re.sub(r"\s+", "", team.official_name).lower(): team.team_id for team in NBA_TEAMS}
_STATUS: dict[str, InjuryStatus] = {"out": "OUT", "doubtful": "Doubtful", "questionable": "Questionable"}
_NOT_SUBMITTED = "not yet submitted"


def number(value: object) -> float | None:
    """A finite float, else ``None``. Booleans and numeric-looking text are not numbers."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _round(value: float | None, places: int) -> float | None:
    return None if value is None else round(value, places)


def _by_team(rows: Iterable[Row]) -> dict[str, Row]:
    found: dict[str, Row] = {}
    for row in rows:
        team_id = _BY_NBA_ID.get(str(row.get("TEAM_ID")))
        if team_id is not None:
            found[team_id] = row
    return found


def _ratings(row: Row | None) -> RatingSet | None:
    if row is None:
        return None
    games = row.get("GP")
    return RatingSet(
        games=games if isinstance(games, int) and not isinstance(games, bool) else None,
        ortg=_round(number(row.get("OFF_RATING")), 1),
        drtg=_round(number(row.get("DEF_RATING")), 1),
        net_rtg=_round(number(row.get("NET_RATING")), 1),
    )


def _factors(advanced: Row | None, factors: Row | None, base: Row | None) -> FourFactors | None:
    if advanced is None and factors is None and base is None:
        return None
    adv, fac = advanced or {}, factors or {}
    fga, fg3a = number((base or {}).get("FGA")), number((base or {}).get("FG3A"))
    three_par = fg3a / fga if fga and fg3a is not None else None
    efg = number(fac.get("EFG_PCT"))
    tov = number(fac.get("TM_TOV_PCT"))
    oreb = number(fac.get("OREB_PCT"))
    return FourFactors(
        pace=_round(number(adv.get("PACE")), 1),
        efg_pct=_round(efg if efg is not None else number(adv.get("EFG_PCT")), 4),
        tov_pct=_round(tov if tov is not None else number(adv.get("TM_TOV_PCT")), 4),
        oreb_pct=_round(oreb if oreb is not None else number(adv.get("OREB_PCT")), 4),
        dreb_pct=_round(number(adv.get("DREB_PCT")), 4),
        ftr=_round(number(fac.get("FTA_RATE")), 4),
        three_par=_round(three_par, 4),
    )


def team_stats_payload(season: str, tables: Mapping[str, Iterable[Row]]) -> TeamStatsPayload:
    """Merge the fetched tables by team. A team appears if any table has a row for it."""

    by_table = {name: _by_team(tables.get(name, [])) for name in (SEASON, LAST10, HOME, ROAD, FACTORS, BASE)}
    team_ids = sorted({team for found in by_table.values() for team in found})
    teams: dict[str, TeamStats] = {}
    for team_id in team_ids:
        teams[team_id] = TeamStats(
            season=_ratings(by_table[SEASON].get(team_id)),
            last10=_ratings(by_table[LAST10].get(team_id)),
            home=_ratings(by_table[HOME].get(team_id)),
            road=_ratings(by_table[ROAD].get(team_id)),
            four_factors=_factors(by_table[SEASON].get(team_id), by_table[FACTORS].get(team_id), by_table[BASE].get(team_id)),
        )
    return TeamStatsPayload(season=season, teams=teams)


# --- injuries ---------------------------------------------------------------------------------


def _fold(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", plain.lower()).strip()


def display_name(raw: str) -> str:
    """``Jackson Jr., Jaren`` -> ``Jaren Jackson Jr.``. A name without a comma is unchanged."""

    text = raw.strip()
    if "," not in text:
        return text
    last, first = (part.strip() for part in text.split(",", 1))
    return f"{first} {last}".strip()


def _game_date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    for pattern in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), pattern).date().isoformat()
        except ValueError:
            continue
    return None


def player_lookup(rows: Iterable[Row]) -> dict[tuple[str, str], tuple[float | None, float | None]]:
    """``(team_id, folded name) -> (mpg, usg_pct)`` from ``LeagueDashPlayerStats`` Advanced, per game."""

    found: dict[tuple[str, str], tuple[float | None, float | None]] = {}
    for row in rows:
        team_id = _BY_NBA_ID.get(str(row.get("TEAM_ID")))
        name = row.get("PLAYER_NAME")
        if team_id is None or not isinstance(name, str):
            continue
        found[(team_id, _fold(name))] = (_round(number(row.get("MIN")), 1), _round(number(row.get("USG_PCT")), 4))
    return found


def injury_payload(
    report_at: str | None,
    rows: Iterable[Row],
    players: Mapping[tuple[str, str], tuple[float | None, float | None]] | None = None,
) -> InjuryPayload:
    """Group official-report rows by team. Probable and Available players are not listed as injured."""

    teams: dict[str, TeamInjuryReport] = {}
    for row in rows:
        team_id = _BY_NAME.get(re.sub(r"\s+", "", str(row.get("Team") or "")).lower())
        if team_id is None:
            continue
        reason = str(row.get("Reason") or "").strip()
        status_text = str(row.get("Current Status") or "").strip().lower()
        report = teams.setdefault(team_id, TeamInjuryReport(submitted=False, game_date=_game_date(row.get("Game Date"))))
        if _NOT_SUBMITTED in reason.lower() or _NOT_SUBMITTED in str(row.get("Player Name") or "").lower():
            continue
        report.submitted = True
        report.game_date = report.game_date or _game_date(row.get("Game Date"))
        status = _STATUS.get(status_text)
        raw_name = row.get("Player Name")
        if status is None or not isinstance(raw_name, str) or not raw_name.strip():
            continue
        name = display_name(raw_name)
        mpg, usg = (players or {}).get((team_id, _fold(name)), (None, None))
        report.players.append(
            InjuredPlayer(player_name=name, status=status, reason=reason or None, mpg=mpg, usg_pct=usg)
        )
    return InjuryPayload(report_at=report_at, teams=teams)
