"""Fetch team stats and the official injury report during a refresh. Never imported by a GET path.

Each fetcher is independent. One that fails adds a warning and the run continues, so odds and Kalshi pricing are
never blocked. Provider libraries (``nba_api``, ``nbainjuries``) are imported inside the live functions only:
they belong to the optional ``collector`` extra and are absent from the Cloud Run image.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from services.nba.matchup_compute import LEAGUE_ZONE
from services.nba.matchup_models import InjuryPayload, TeamStatsPayload
from services.nba.matchup_stats import (
    BASE,
    FACTORS,
    HOME,
    LAST10,
    ROAD,
    SEASON,
    injury_payload,
    player_lookup,
    team_stats_payload,
)
from services.nba.matchup_store import INJURIES, TEAM_STATS, StoredSnapshot, make_snapshot

logger = logging.getLogger(__name__)

PLAYERS = "players"
PROVIDER_TIMEOUT_SECONDS = 30
REPORT_LOOKBACK_STEPS = 48  # 15-minute steps, 12 hours


class FetcherUnavailable(RuntimeError):
    """A provider library or report is not available in this environment."""


@dataclass(frozen=True)
class TableSpec:
    name: str
    endpoint: Literal["team", "player"]
    params: dict[str, object]


Row = dict[str, object]
TableFetch = Callable[[TableSpec], list[Row]]
#: Returns the report timestamp (ISO, UTC) and the report rows.
InjuryFetch = Callable[[datetime], tuple[str | None, list[Row]]]


@dataclass
class MatchupFetchResult:
    snapshots: list[StoredSnapshot] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def season_label(moment: datetime) -> str:
    """``2026-27`` for any date from October 2026 through September 2027, in Eastern time."""

    local = moment.astimezone(LEAGUE_ZONE)
    start = local.year if local.month >= 10 else local.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def table_specs(season: str) -> list[TableSpec]:
    base: dict[str, object] = {"season": season, "per_mode_detailed": "PerGame", "timeout": PROVIDER_TIMEOUT_SECONDS}
    advanced = {**base, "measure_type_detailed_defense": "Advanced"}
    return [
        TableSpec(SEASON, "team", advanced),
        TableSpec(LAST10, "team", {**advanced, "last_n_games": 10}),
        TableSpec(HOME, "team", {**advanced, "location_nullable": "Home"}),
        TableSpec(ROAD, "team", {**advanced, "location_nullable": "Road"}),
        TableSpec(FACTORS, "team", {**base, "measure_type_detailed_defense": "Four Factors"}),
        TableSpec(BASE, "team", {**base, "measure_type_detailed_defense": "Base"}),
        TableSpec(PLAYERS, "player", advanced),
    ]


def collect_matchup(
    moment: datetime,
    *,
    table_fetch: TableFetch | None = None,
    injury_fetch: InjuryFetch | None = None,
) -> MatchupFetchResult:
    """Fetch what is available. Always returns; failures become warnings."""

    result = MatchupFetchResult()
    fetch_table = table_fetch or live_table_fetch
    fetch_injuries = injury_fetch or live_injury_fetch
    season = season_label(moment)

    tables: dict[str, list[Row]] = {}
    for spec in table_specs(season):
        try:
            tables[spec.name] = fetch_table(spec)
        except Exception as exc:  # noqa: BLE001 - third-party boundary: categorize, warn, continue
            _warn(result, f"team stats table {spec.name} was not fetched ({_category(exc)})", exc)
    team_payload: TeamStatsPayload = team_stats_payload(season, tables)
    if team_payload.teams:
        result.snapshots.append(make_snapshot(TEAM_STATS, moment, team_payload))
    else:
        result.warnings.append("team stats snapshot was not stored: no table returned team rows")

    try:
        report_at, rows = fetch_injuries(moment)
    except Exception as exc:  # noqa: BLE001 - third-party boundary
        _warn(result, f"injury report was not fetched ({_category(exc)})", exc)
        return result
    injuries: InjuryPayload = injury_payload(report_at, rows, player_lookup(tables.get(PLAYERS, [])))
    if injuries.teams:
        result.snapshots.append(make_snapshot(INJURIES, moment, injuries))
    else:
        result.warnings.append("injury snapshot was not stored: the report had no team rows")
    return result


def _category(exc: Exception) -> str:
    """Retryable: network, timeout, rate limit. Fatal: anything else, such as a changed schema."""

    retryable = isinstance(exc, (TimeoutError, ConnectionError, OSError)) or type(exc).__name__ in {
        "ReadTimeout",
        "ConnectTimeout",
        "ConnectionError",
        "HTTPError",
        "Timeout",
    }
    return f"retryable: {type(exc).__name__}" if retryable else f"fatal: {type(exc).__name__}"


def _warn(result: MatchupFetchResult, message: str, exc: Exception) -> None:
    logger.warning("%s: %s", message, exc)
    result.warnings.append(message)


# --- live providers (not exercised by tests) --------------------------------------------------------


def live_table_fetch(spec: TableSpec) -> list[Row]:
    try:
        from nba_api.stats.endpoints import LeagueDashPlayerStats, LeagueDashTeamStats
    except ImportError as exc:
        raise FetcherUnavailable("nba_api is not installed; run `uv sync --extra collector`") from exc
    endpoint = LeagueDashTeamStats if spec.endpoint == "team" else LeagueDashPlayerStats
    key = "LeagueDashTeamStats" if spec.endpoint == "team" else "LeagueDashPlayerStats"
    return list(endpoint(**spec.params).get_normalized_dict()[key])


def live_injury_fetch(moment: datetime) -> tuple[str | None, list[Row]]:
    """The newest published official report, searched backward in 15-minute steps."""

    try:
        from nbainjuries import injury
    except ImportError as exc:
        raise FetcherUnavailable("nbainjuries is not installed (it also needs a Java runtime)") from exc
    cursor = moment.astimezone(LEAGUE_ZONE).replace(second=0, microsecond=0)
    cursor -= timedelta(minutes=cursor.minute % 15)
    for _ in range(REPORT_LOOKBACK_STEPS):
        naive = cursor.replace(tzinfo=None)
        if injury.check_reportvalid(naive):
            frame = injury.get_reportdata(naive, return_df=True)
            return cursor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), frame.to_dict("records")
        cursor -= timedelta(minutes=15)
    raise FetcherUnavailable("no official injury report was published in the last 12 hours")
