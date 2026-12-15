"""NBA Live Radar. One tick writes today's slate; the board read never calls a provider.

Live data comes from ESPN's public site API. The NBA CDN blocks Cloud Run with an Akamai 403.
"""

from __future__ import annotations

import hmac
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from services.nba.ats_log import clear_log_cache
from services.nba.kalshi_client import GameBook, fetch_nba_books, quote_for
from services.nba.radar_rules import (
    ScoreSnapshot,
    buy_low_favorite,
    cooldown_blocks,
    pick_run_baseline,
    scoring_run,
)
from services.nba.radar_signals import receipt_stamp, signal_view
from services.nba.team_state import TeamStateFeedError, fetch_team_states, leaderboard_row, lookup_state, public_state
from services.nfl.team_state import NflStateFeedError
from services.nfl.team_state import fetch_team_states as fetch_nfl_team_states
from services.nfl.team_state import leaderboard_row as nfl_leaderboard_row

logger = logging.getLogger("radar")

router = APIRouter(tags=["radar"])

SECRET_HEADER = "X-Radar-Secret"
SECRET_ENV = "RADAR_SECRET"
FEED_TIMEOUT_SECONDS = 8
FRESH_SECONDS = 5 * 60
BOX_WORKERS = 6
SNAPSHOT_LOOKBACK = 40
ALERT_TTL = timedelta(minutes=10)
ALERT_BASE = frozenset({"game_id", "rule_type", "headline", "context_line", "created_at", "expires_at"})
SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
ESPN_STATUS = {"pre": 1, "in": 2, "post": 3}
EASTERN = ZoneInfo("America/New_York")
KALSHI_KEYS = (
    "kalshi_home_ticker",
    "kalshi_home_bid",
    "kalshi_home_ask",
    "kalshi_away_ticker",
    "kalshi_away_bid",
    "kalshi_away_ask",
    "kalshi_volume",
)
ENRICHMENT_KEYS = (
    "kalshi_open_interest",
    "kalshi_open_home_ask",
    "kalshi_open_away_ask",
    "away_fg",
    "home_fg",
    "away_ft",
    "home_ft",
)
SHOOTING_KEYS = ("away_fg", "home_fg", "away_ft", "home_ft")
THREE_STAT = "threePointFieldGoalsMade-threePointFieldGoalsAttempted"
FG_STAT = "fieldGoalsMade-fieldGoalsAttempted"
FT_STAT = "freeThrowsMade-freeThrowsAttempted"
THREE_PCT_STAT = "threePointFieldGoalPct"
TURNOVER_STAT = "turnovers"


class RadarFeedError(Exception):
    """The NBA live feed did not answer. The tick can be retried."""


class RadarStoreError(Exception):
    """Supabase rejected a read or write. Retrying will not fix a missing table or key."""


class TickResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    live_games: int
    alerts_created: int = 0
    tick_ms: int


class AtsSyncResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    league: str
    teams_updated: int
    synced_at: str


class RadarAlertOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_type: str
    headline: str
    context_line: str
    created_at: str
    expires_at: str
    kalshi_home_bid: int | None = None
    kalshi_home_ask: int | None = None
    kalshi_away_bid: int | None = None
    kalshi_away_ask: int | None = None


class TeamStateOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state_tag: str
    streak: str
    l10: str
    ats_record: str
    ats_roi_pct: float | None
    point_diff: float | None


class TeamStateSync(BaseModel):
    model_config = ConfigDict(extra="forbid")

    synced: int
    updated_at: str


class TeamProfitOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_abbr: str
    team_name: str
    wins: int | None
    losses: int | None
    ties: int | None = None
    win_pct: float | None
    point_diff: float | None
    streak: str
    l10_wins: int | None
    l10_losses: int | None
    ats_wins: int | None
    ats_losses: int | None
    ats_pushes: int | None
    ats_win_pct: float | None
    ats_margin: float | None
    ats_roi_pct: float | None
    back_net_units: float | None
    fade_net_units: float | None
    fade_roi_pct: float | None
    state_tag: str
    updated_at: str | None


class TeamStateBoard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updated_at: str | None
    teams: list[TeamProfitOut]


class RadarGameOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_id: str
    away_team: str
    home_team: str
    away_score: int
    home_score: int
    period: int
    clock: str
    game_status: int
    pregame_favorite: str | None
    pregame_spread: float | None
    away_3pt: str
    home_3pt: str
    away_to: int
    home_to: int
    current_run_text: str
    updated_at: str | None
    away_state: TeamStateOut | None = None
    home_state: TeamStateOut | None = None
    kalshi_home_bid: int | None = None
    kalshi_home_ask: int | None = None
    kalshi_away_bid: int | None = None
    kalshi_away_ask: int | None = None
    kalshi_open_interest: int | None = None
    kalshi_open_home_ask: int | None = None
    kalshi_open_away_ask: int | None = None
    alerts: list[RadarAlertOut]


class RadarBoard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    last_tick_at: str | None
    games: list[RadarGameOut]


class SignalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    game_id: str
    alert_type: str
    team_abbr: str
    opponent_abbr: str
    pregame_spread: float | None
    trigger_score: str
    trigger_clock: str
    current_score: str | None
    game_status: int | None
    state_tag: str | None
    ats_roi_pct: float | None
    outcome: str | None
    created_at: str


def secret_matches(provided: str | None, expected: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())


@router.post("/internal/radar/tick")
def radar_tick(x_radar_secret: str | None = Header(default=None, alias=SECRET_HEADER)) -> TickResult:
    if not secret_matches(x_radar_secret, os.environ.get(SECRET_ENV, "")):
        raise HTTPException(status_code=401, detail="invalid radar secret")
    started = time.perf_counter()
    try:
        summary = run_tick()
    except RadarFeedError as exc:
        logger.warning("radar feed unavailable: %s", exc)
        raise HTTPException(status_code=502, detail="nba live feed unavailable") from exc
    except RadarStoreError as exc:
        logger.error("radar store failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc
    summary["tick_ms"] = int((time.perf_counter() - started) * 1000)
    return TickResult(**summary)


@router.post("/internal/radar/sync-team-state")
def sync_team_state(x_radar_secret: str | None = Header(default=None, alias=SECRET_HEADER)) -> TeamStateSync:
    if not secret_matches(x_radar_secret, os.environ.get(SECRET_ENV, "")):
        raise HTTPException(status_code=401, detail="invalid radar secret")
    try:
        rows = fetch_team_states()
    except TeamStateFeedError as exc:
        logger.warning("team state feed unavailable: %s", exc)
        raise HTTPException(status_code=502, detail="team state feed unavailable") from exc
    try:
        _write_team_state(rows)
    except RadarStoreError as exc:
        logger.error("team state store failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc
    try:
        _sync_nfl_state()
    except Exception as exc:
        logger.warning("nfl team state sync failed: %s", exc)
    return TeamStateSync(synced=len(rows), updated_at=str(rows[0]["updated_at"]))


@router.post("/internal/radar/sync-nfl-state")
def sync_nfl_state(x_radar_secret: str | None = Header(default=None, alias=SECRET_HEADER)) -> TeamStateSync:
    if not secret_matches(x_radar_secret, os.environ.get(SECRET_ENV, "")):
        raise HTTPException(status_code=401, detail="invalid radar secret")
    try:
        synced = _sync_nfl_state()
    except NflStateFeedError as exc:
        logger.warning("nfl team state feed unavailable: %s", exc)
        raise HTTPException(status_code=502, detail="nfl team state feed unavailable") from exc
    except RadarStoreError as exc:
        logger.error("nfl team state store failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc
    return synced


@router.get("/nfl/team-state")
def read_nfl_team_state() -> TeamStateBoard:
    try:
        return load_nfl_team_state()
    except RadarStoreError as exc:
        logger.error("nfl team state read failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc


@router.get("/nba/team-state")
def read_team_state() -> TeamStateBoard:
    try:
        return load_team_state()
    except RadarStoreError as exc:
        logger.error("team state read failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc


@router.get("/nba/radar/alerts")
def read_radar_alerts() -> list[SignalOut]:
    try:
        return load_recent_signals(datetime.now(timezone.utc))
    except RadarStoreError as exc:
        logger.error("radar alerts read failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc


@router.get("/api/radar")
def read_radar() -> RadarBoard:
    try:
        return load_board(datetime.now(timezone.utc))
    except RadarStoreError as exc:
        logger.error("radar read failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc


def run_tick(now: datetime | None = None) -> dict[str, Any]:
    """Pull today's slate, enrich live games, and write games, snapshots, and alerts."""

    moment = now or datetime.now(timezone.utc)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending_books = pool.submit(_safe_kalshi_books)
        slate = _scoreboard()
        if not slate:
            # An empty document is not proof the day is empty. Leave the last good slate in place.
            return {"status": "idle", "live_games": 0, "alerts_created": 0}
        saved = _saved_lines()
        lines = _lines_for_missing(slate, saved)
        rows = [_basic_row(game, saved.get(str(game["gameId"])), lines.get(str(game["gameId"])), moment) for game in slate]
        keep_ids = [row["game_id"] for row in rows]
        live = [game for game in slate if int(game.get("gameStatus") or 0) == 2]
        boxes = _box_scores([str(game["gameId"]) for game in live]) if live else {}
        books = _kalshi_result(pending_books)
    quotes = {
        row["game_id"]: quote_for(books, row["away_team"], row["home_team"], game.get("gameDate"))
        for game, row in zip(slate, rows, strict=True)
    }
    if not live:
        _write_games([_game_write_row(row, quotes.get(row["game_id"]) or {}, saved.get(row["game_id"])) for row in rows], keep_ids)
        _refresh_nba_ats_if_final(slate, saved)
        return {"status": "idle", "live_games": 0, "alerts_created": 0}

    _write_games(rows, keep_ids)
    states = _team_states()
    alerts_created = 0
    enriched: list[dict[str, Any]] = []
    for game, row in zip(slate, rows, strict=True):
        if int(game.get("gameStatus") or 0) != 2:
            enriched.append(row)
            continue
        game_id = str(game["gameId"])
        summary = boxes.get(game_id)
        if summary is None:
            # Score and clock stay on the scoreboard values already written into the row.
            enriched.append(row)
            continue
        current = _apply_summary(row, summary)
        if int(current["game_status"]) != 2:
            current["current_run_text"] = ""
            enriched.append(current)
            continue
        _insert_snapshot(current, moment, quotes.get(game_id) or {}, saved.get(game_id))
        baseline = pick_run_baseline(_recent_snapshots(game_id), moment)
        assessment = (
            scoring_run(
                away_team=current["away_team"],
                home_team=current["home_team"],
                away_score=current["away_score"],
                home_score=current["home_score"],
                then_away=baseline.away_score,
                then_home=baseline.home_score,
            )
            if baseline is not None
            else None
        )
        current["current_run_text"] = assessment.current_run_text if assessment is not None else ""
        pending = [
            buy_low_favorite(
                period=current["period"],
                pregame_spread=current["pregame_spread"],
                pregame_favorite=current["pregame_favorite"],
                away_team=current["away_team"],
                home_team=current["home_team"],
                away_score=current["away_score"],
                home_score=current["home_score"],
                favorite_state=_favorite_tag(states, current.get("pregame_favorite")),
            )
        ]
        if assessment is not None and assessment.alert is not None:
            pending.append(assessment.alert)
        for alert in pending:
            if alert is None:
                continue
            if cooldown_blocks(_active_expiry(game_id, alert.rule_type, moment), moment):
                continue
            _insert_alert(game_id, alert.rule_type, alert.headline, alert.context_line, moment, current, _alert_quote(quotes.get(game_id) or {}))
            alerts_created += 1
        enriched.append(current)

    _write_games(
        [_game_write_row(row, quotes.get(row["game_id"]) or {}, saved.get(row["game_id"])) for row in enriched],
        keep_ids,
    )
    _refresh_nba_ats_if_final(slate, saved)
    return {"status": "ok", "live_games": len(live), "alerts_created": alerts_created}


def load_board(now: datetime) -> RadarBoard:
    client = _client()
    games = _rows(_execute(client.table("radar_games").select("*")))
    alerts = _live_alerts(client, now)
    by_game: dict[str, list[dict[str, Any]]] = {}
    for alert in alerts:
        by_game.setdefault(str(alert["game_id"]), []).append(alert)
    states = _team_states()
    board: list[RadarGameOut] = []
    for game in games:
        attached = sorted(by_game.get(str(game["game_id"]), []), key=lambda item: str(item.get("created_at") or ""), reverse=True)
        board.append(
            RadarGameOut(
                game_id=str(game["game_id"]),
                away_team=str(game["away_team"]),
                home_team=str(game["home_team"]),
                away_score=int(game["away_score"] or 0),
                home_score=int(game["home_score"] or 0),
                period=int(game["period"] or 0),
                clock=str(game.get("clock") or ""),
                game_status=int(game["game_status"]),
                pregame_favorite=game.get("pregame_favorite"),
                pregame_spread=None if game.get("pregame_spread") is None else float(game["pregame_spread"]),
                away_3pt=str(game.get("away_3pt") or ""),
                home_3pt=str(game.get("home_3pt") or ""),
                away_to=int(game.get("away_to") or 0),
                home_to=int(game.get("home_to") or 0),
                current_run_text=str(game.get("current_run_text") or ""),
                updated_at=None if game.get("updated_at") is None else str(game["updated_at"]),
                kalshi_home_bid=_optional_int(game.get("kalshi_home_bid")),
                kalshi_home_ask=_optional_int(game.get("kalshi_home_ask")),
                kalshi_away_bid=_optional_int(game.get("kalshi_away_bid")),
                kalshi_away_ask=_optional_int(game.get("kalshi_away_ask")),
                kalshi_open_interest=_optional_int(game.get("kalshi_open_interest")),
                kalshi_open_home_ask=_optional_int(game.get("kalshi_open_home_ask")),
                kalshi_open_away_ask=_optional_int(game.get("kalshi_open_away_ask")),
                away_state=_state_out(states, game.get("away_team")),
                home_state=_state_out(states, game.get("home_team")),
                alerts=[
                    RadarAlertOut(
                        rule_type=str(alert["rule_type"]),
                        headline=str(alert["headline"]),
                        context_line=str(alert["context_line"]),
                        created_at=str(alert["created_at"]),
                        expires_at=str(alert["expires_at"]),
                        kalshi_home_bid=_optional_int(alert.get("kalshi_home_bid")),
                        kalshi_home_ask=_optional_int(alert.get("kalshi_home_ask")),
                        kalshi_away_bid=_optional_int(alert.get("kalshi_away_bid")),
                        kalshi_away_ask=_optional_int(alert.get("kalshi_away_ask")),
                    )
                    for alert in attached
                ],
            )
        )
    board.sort(key=_board_sort)
    stamps = [game.updated_at for game in board if game.updated_at]
    return RadarBoard(last_tick_at=max(stamps) if stamps else None, games=board)


def _board_sort(game: RadarGameOut) -> tuple[int, int, str]:
    alert_rank = 0 if game.alerts else 1
    status_rank = {2: 0, 1: 1, 3: 2}.get(game.game_status, 3)
    return (alert_rank, status_rank, game.game_id)


def _espn_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(FEED_TIMEOUT_SECONDS))


def _get_json(client: httpx.Client, url: str, params: dict[str, str] | None = None) -> dict[str, Any]:
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        raise RadarFeedError("espn request failed") from exc
    if not isinstance(payload, dict):
        raise RadarFeedError("espn payload was not an object")
    return payload


def _scoreboard() -> list[dict[str, Any]]:
    try:
        with _espn_client() as client:
            payload = _get_json(client, SCOREBOARD_URL)
    except RadarFeedError:
        raise
    except Exception as exc:
        raise RadarFeedError("scoreboard request failed") from exc
    events = payload.get("events")
    if not isinstance(events, list):
        raise RadarFeedError("scoreboard payload has no events list")
    slate: list[dict[str, Any]] = []
    for event in events:
        game = _event_game(event)
        if game is not None:
            slate.append(game)
    return slate


def _event_game(event: Any) -> dict[str, Any] | None:
    """One ESPN event, normalized to the slate row the tick already understands."""

    if not isinstance(event, dict) or not event.get("id"):
        return None
    competitions = event.get("competitions") or []
    competition = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
    status = event.get("status") if isinstance(event.get("status"), dict) else {}
    if not status and isinstance(competition.get("status"), dict):
        status = competition["status"]
    state = str(((status.get("type") or {}) if isinstance(status.get("type"), dict) else {}).get("state") or "").lower()
    game_status = ESPN_STATUS.get(state)
    if game_status is None:
        return None
    teams: dict[str, dict[str, Any]] = {}
    for competitor in competition.get("competitors") or []:
        if not isinstance(competitor, dict):
            continue
        side = str(competitor.get("homeAway") or "").lower()
        abbreviation = str(((competitor.get("team") or {}) if isinstance(competitor.get("team"), dict) else {}).get("abbreviation") or "").upper()
        if side not in {"home", "away"} or not abbreviation:
            continue
        teams[side] = {"teamTricode": abbreviation, "score": _int_score(competitor.get("score"))}
        fg, ft = _shooting_from_block(competitor)
        if fg:
            teams[side]["fg"] = fg
        if ft:
            teams[side]["ft"] = ft
    if "home" not in teams or "away" not in teams:
        return None
    odds_list = competition.get("odds") or []
    odds = odds_list[0] if odds_list and isinstance(odds_list[0], dict) else None
    try:
        period = int(status.get("period") or 0)
    except (TypeError, ValueError):
        period = 0
    return {
        "gameId": str(event["id"]),
        "gameStatus": game_status,
        "period": period,
        "gameClock": str(status.get("displayClock") or ""),
        "gameDate": _slate_date(event.get("date") or competition.get("date")),
        "awayTeam": teams["away"],
        "homeTeam": teams["home"],
        "awayFg": str(teams["away"].get("fg") or ""),
        "homeFg": str(teams["home"].get("fg") or ""),
        "awayFt": str(teams["away"].get("ft") or ""),
        "homeFt": str(teams["home"].get("ft") or ""),
        "spreadLine": _spread_from_odds(odds),
    }


def _lines_for_missing(slate: list[dict[str, Any]], saved: dict[str, dict[str, Any]]) -> dict[str, tuple[str, float]]:
    """Pregame lines ride on the scoreboard. Only a scheduled game with no saved line is filled."""

    lines: dict[str, tuple[str, float]] = {}
    for game in slate:
        if int(game.get("gameStatus") or 0) != 1:
            continue
        game_id = str(game["gameId"])
        if _saved_line(saved.get(game_id)) is not None:
            continue
        line = game.get("spreadLine")
        if isinstance(line, tuple) and len(line) == 2:
            lines[game_id] = (str(line[0]), float(line[1]))
    return lines


def _spread_from_odds(odds: dict[str, Any] | None) -> tuple[str, float] | None:
    """Favorite tricode and a negative spread from ``competitions[0].odds[0]``.

    ESPN's ``spread`` is the home number: negative when the home team is favored.
    """

    if not isinstance(odds, dict):
        return None
    home = odds.get("homeTeamOdds") if isinstance(odds.get("homeTeamOdds"), dict) else {}
    away = odds.get("awayTeamOdds") if isinstance(odds.get("awayTeamOdds"), dict) else {}
    home_code = str(((home.get("team") or {}) if isinstance(home.get("team"), dict) else {}).get("abbreviation") or "").upper()
    away_code = str(((away.get("team") or {}) if isinstance(away.get("team"), dict) else {}).get("abbreviation") or "").upper()
    try:
        home_spread = float(odds["spread"])
    except (KeyError, TypeError, ValueError):
        return None
    if home_spread == 0:
        return None
    if home.get("favorite") is True and home_spread < 0 and home_code:
        return home_code, home_spread
    if away.get("favorite") is True and home_spread > 0 and away_code:
        return away_code, -abs(home_spread)
    return None


def _box_scores(game_ids: list[str]) -> dict[str, dict[str, Any] | None]:
    if not game_ids:
        return {}

    def load(game_id: str) -> dict[str, Any] | None:
        try:
            with _espn_client() as client:
                payload = _get_json(client, SUMMARY_URL, {"event": game_id})
        except Exception as exc:
            logger.warning("radar summary failed game_id=%s: %s", game_id, exc)
            return None
        teams = (payload.get("boxscore") or {}).get("teams") if isinstance(payload.get("boxscore"), dict) else None
        if not isinstance(teams, list):
            return None
        return _summary_stats(teams)

    found: dict[str, dict[str, Any] | None] = {}
    with ThreadPoolExecutor(max_workers=BOX_WORKERS) as pool:
        futures = {pool.submit(load, game_id): game_id for game_id in game_ids}
        for future, game_id in futures.items():
            try:
                found[game_id] = future.result()
            except Exception as exc:
                logger.warning("radar summary worker failed game_id=%s: %s", game_id, exc)
                found[game_id] = None
    return found


def _summary_stats(teams: list[Any]) -> dict[str, Any] | None:
    """3PT line and turnovers keyed by homeAway. None when the summary has neither side."""

    parsed: dict[str, Any] = {}
    for block in teams:
        if not isinstance(block, dict):
            continue
        side = str(block.get("homeAway") or "").lower()
        if side not in {"home", "away"}:
            continue
        statistics = {
            str(item.get("name")): item
            for item in (block.get("statistics") or [])
            if isinstance(item, dict) and item.get("name")
        }
        three = _three_from_stat(statistics.get(THREE_STAT), statistics.get(THREE_PCT_STAT))
        turnovers = _turnover_from_stat(statistics.get(TURNOVER_STAT))
        fg, ft = _shooting_pair(statistics)
        if three:
            parsed[f"{side}_3pt"] = three
        if turnovers is not None:
            parsed[f"{side}_to"] = turnovers
        if fg:
            parsed[f"{side}_fg"] = fg
        if ft:
            parsed[f"{side}_ft"] = ft
    if not parsed:
        return None
    return parsed


def _basic_row(
    game: dict[str, Any],
    previous: dict[str, Any] | None,
    fresh_line: tuple[str, float] | None,
    moment: datetime,
) -> dict[str, Any]:
    away = game.get("awayTeam") or {}
    home = game.get("homeTeam") or {}
    status = int(game.get("gameStatus") or 0)
    favorite, spread = _frozen_line(previous, fresh_line, status)
    prior_3 = previous or {}
    return {
        "game_id": str(game["gameId"]),
        "away_team": str(away.get("teamTricode") or ""),
        "home_team": str(home.get("teamTricode") or ""),
        "away_score": int(away.get("score") or 0),
        "home_score": int(home.get("score") or 0),
        "period": int(game.get("period") or 0),
        "clock": str(game.get("gameClock") or ""),
        "game_status": status,
        "pregame_favorite": favorite,
        "pregame_spread": spread,
        "away_3pt": str(prior_3.get("away_3pt") or ""),
        "home_3pt": str(prior_3.get("home_3pt") or ""),
        "away_fg": _kept_shooting(prior_3, game, "away_fg", "awayFg"),
        "home_fg": _kept_shooting(prior_3, game, "home_fg", "homeFg"),
        "away_ft": _kept_shooting(prior_3, game, "away_ft", "awayFt"),
        "home_ft": _kept_shooting(prior_3, game, "home_ft", "homeFt"),
        "away_to": int(prior_3.get("away_to") or 0),
        "home_to": int(prior_3.get("home_to") or 0),
        "current_run_text": "" if status != 2 else str(prior_3.get("current_run_text") or ""),
        "updated_at": moment.isoformat(),
    }


def _frozen_line(
    previous: dict[str, Any] | None,
    fresh_line: tuple[str, float] | None,
    status: int,
) -> tuple[str | None, float | None]:
    """A saved line is kept. A new line is written only for a scheduled game that has none."""

    saved = _saved_line(previous)
    if saved is not None:
        return saved
    if status == 1 and fresh_line is not None:
        return fresh_line
    return None, None


def _saved_line(previous: dict[str, Any] | None) -> tuple[str, float] | None:
    if not previous:
        return None
    favorite = previous.get("pregame_favorite")
    spread = previous.get("pregame_spread")
    if not favorite or spread is None:
        return None
    return str(favorite), float(spread)


def _apply_summary(row: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any]:
    """Threes and turnovers come from the summary. Score, period, and clock stay on the scoreboard row."""

    updated = dict(row)
    if summary.get("away_3pt"):
        updated["away_3pt"] = summary["away_3pt"]
    if summary.get("home_3pt"):
        updated["home_3pt"] = summary["home_3pt"]
    if summary.get("away_to") is not None:
        updated["away_to"] = int(summary["away_to"])
    if summary.get("home_to") is not None:
        updated["home_to"] = int(summary["home_to"])
    for key in SHOOTING_KEYS:
        if summary.get(key):
            updated[key] = summary[key]
    return updated


def _three_from_stat(made_attempted: Any, percentage: Any) -> str:
    display = str((made_attempted or {}).get("displayValue") or "") if isinstance(made_attempted, dict) else ""
    if "-" not in display:
        return ""
    made_text, attempted_text = display.split("-", 1)
    try:
        made = int(made_text)
        attempted = int(attempted_text)
    except ValueError:
        return ""
    raw = (percentage or {}).get("displayValue") if isinstance(percentage, dict) else None
    try:
        pct = float(raw) if raw not in (None, "") else (100.0 * made / attempted if attempted else 0.0)
    except (TypeError, ValueError):
        pct = 100.0 * made / attempted if attempted else 0.0
    return f"{made}/{attempted} ({round(pct)}%)"


def _turnover_from_stat(stat: Any) -> int | None:
    if not isinstance(stat, dict):
        return None
    try:
        return int(float(stat.get("displayValue")))
    except (TypeError, ValueError):
        return None


def _int_score(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _insert_snapshot(
    row: dict[str, Any],
    moment: datetime,
    quote: dict[str, Any],
    previous: dict[str, Any] | None,
) -> None:
    _insert_tolerant("radar_snapshots", _snapshot_row(row, moment, quote, previous))


def _recent_snapshots(game_id: str) -> list[ScoreSnapshot]:
    rows = _rows(
        _execute(
            _client()
            .table("radar_snapshots")
            .select("away_score,home_score,captured_at")
            .eq("game_id", game_id)
            .order("captured_at", desc=True)
            .limit(SNAPSHOT_LOOKBACK)
        )
    )
    snapshots: list[ScoreSnapshot] = []
    for row in rows:
        captured = _parse_ts(row.get("captured_at"))
        if captured is None:
            continue
        snapshots.append(
            ScoreSnapshot(
                captured_at=captured,
                away_score=int(row["away_score"]),
                home_score=int(row["home_score"]),
            )
        )
    return snapshots


def _active_expiry(game_id: str, rule_type: str, now: datetime) -> datetime | None:
    rows = _rows(
        _execute(
            _client()
            .table("radar_alerts")
            .select("expires_at")
            .eq("game_id", game_id)
            .eq("rule_type", rule_type)
            .gt("expires_at", now.isoformat())
            .limit(1)
        )
    )
    if not rows:
        return None
    return _parse_ts(rows[0].get("expires_at"))


def _insert_alert(
    game_id: str,
    rule_type: str,
    headline: str,
    context_line: str,
    moment: datetime,
    game: dict[str, Any],
    quote: dict[str, Any],
) -> None:
    _insert_tolerant(
        "radar_alerts",
        {
            "game_id": game_id,
            "rule_type": rule_type,
            "headline": headline,
            "context_line": context_line,
            "created_at": moment.isoformat(),
            "expires_at": (moment + ALERT_TTL).isoformat(),
            **receipt_stamp(game, rule_type, headline),
            **quote,
        },
    )


def load_recent_signals(now: datetime) -> list[SignalOut]:
    """Alerts from the last 48 hours, newest first. A missing game does not drop the receipt."""

    cutoff = (now - timedelta(hours=48)).isoformat()
    alerts = _alert_rows(cutoff)
    game_ids = [str(alert.get("game_id") or "") for alert in alerts if alert.get("game_id")]
    games = _optional_games(game_ids)
    states = _team_states()
    receipts: list[SignalOut] = []
    for alert in alerts:
        team = str(alert.get("team_abbr") or "").strip()
        if not team:
            continue
        game_id = str(alert.get("game_id") or "")
        game = games.get(game_id)
        latest = None if game is not None and int(game.get("game_status") or 0) == 3 else _optional_snapshot(game_id)
        view = signal_view(alert, game, latest, lookup_state(states, team))
        receipts.append(SignalOut(**view))
    return receipts


def _alert_rows(cutoff: str) -> list[dict[str, Any]]:
    """Last 48 hours by created_at. expires_at is the live-card cooldown, not this filter."""

    columns = (
        "id,game_id,rule_type,headline,context_line,created_at,team_abbr,opponent_abbr,"
        "pregame_favorite,pregame_spread,away_team,home_team,trigger_away_score,trigger_home_score,"
        "trigger_period,trigger_clock"
    )
    try:
        return _rows(_execute(_alert_query(columns, cutoff)))
    except RadarStoreError:
        logger.exception("radar alerts query failed for created_at >= %s", cutoff)
        raise


def _alert_query(columns: str, cutoff: str) -> Any:
    return (
        _client()
        .table("radar_alerts")
        .select(columns)
        .gte("created_at", cutoff)
        .order("created_at", desc=True)
        .limit(25)
    )


def _optional_games(game_ids: list[str]) -> dict[str, dict[str, Any]]:
    try:
        return _games_by_id(game_ids)
    except RadarStoreError:
        logger.exception("radar games enrich failed for %s", game_ids)
        return {}


def _optional_snapshot(game_id: str) -> dict[str, Any] | None:
    try:
        return _latest_snapshot(game_id)
    except RadarStoreError:
        logger.exception("radar snapshot enrich failed for game %s", game_id)
        return None


def _games_by_id(game_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not game_ids:
        return {}
    rows = _rows(_execute(_client().table("radar_games").select("*").in_("game_id", list(dict.fromkeys(game_ids)))))
    return {str(row.get("game_id") or ""): row for row in rows}


def _latest_snapshot(game_id: str) -> dict[str, Any] | None:
    if not game_id:
        return None
    rows = _rows(
        _execute(
            _client()
            .table("radar_snapshots")
            .select("away_score,home_score,period,clock,captured_at")
            .eq("game_id", game_id)
            .order("captured_at", desc=True)
            .limit(1)
        )
    )
    return rows[0] if rows else None


def _missing_receipt_columns(exc: RadarStoreError) -> bool:
    text = str(exc).lower()
    return "column" in text or "schema cache" in text


def _saved_lines() -> dict[str, dict[str, Any]]:
    rows = _rows(_execute(_client().table("radar_games").select("*")))
    return {str(row["game_id"]): row for row in rows}


def _team_states() -> dict[str, dict[str, Any]]:
    """Club form keyed by ESPN tricode. A missing table leaves the board without state."""

    try:
        rows = _rows(_execute(_client().table("nba_team_state").select("*")))
    except RadarStoreError as exc:
        logger.warning("team state unavailable: %s", exc)
        return {}
    return {str(row.get("team_abbr") or "").upper(): row for row in rows if row.get("team_abbr")}


def _sync_nfl_state() -> TeamStateSync:
    rows = fetch_nfl_team_states()
    _write_nfl_state(rows)
    return TeamStateSync(synced=len(rows), updated_at=str(rows[0]["updated_at"]))


def load_nfl_team_state() -> TeamStateBoard:
    rows = _rows(_execute(_client().table("nfl_team_state").select("*")))
    teams = [TeamProfitOut(**nfl_leaderboard_row(row)) for row in rows]
    teams.sort(key=lambda team: (team.ats_roi_pct is None, -(team.ats_roi_pct or 0.0), team.team_abbr))
    stamps = [team.updated_at for team in teams if team.updated_at]
    return TeamStateBoard(updated_at=max(stamps) if stamps else None, teams=teams)


def _write_nfl_state(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise RadarStoreError("nfl team state sync produced no rows")
    client = _client()
    _execute(client.table("nfl_team_state").upsert(rows, on_conflict="team_abbr"))
    keep = {str(row["team_abbr"]) for row in rows}
    for saved in _rows(_execute(client.table("nfl_team_state").select("team_abbr"))):
        abbr = str(saved.get("team_abbr") or "")
        if abbr and abbr not in keep:
            _execute(client.table("nfl_team_state").delete().eq("team_abbr", abbr))


def load_team_state() -> TeamStateBoard:
    rows = _rows(_execute(_client().table("nba_team_state").select("*")))
    teams = [TeamProfitOut(**leaderboard_row(row)) for row in rows]
    teams.sort(key=lambda team: (team.ats_roi_pct is None, -(team.ats_roi_pct or 0.0), team.team_abbr))
    stamps = [team.updated_at for team in teams if team.updated_at]
    return TeamStateBoard(updated_at=max(stamps) if stamps else None, teams=teams)


def _favorite_tag(states: dict[str, dict[str, Any]], favorite: Any) -> str | None:
    row = lookup_state(states, favorite)
    tag = row.get("state_tag") if row else None
    return str(tag) if tag else None


def _state_out(states: dict[str, dict[str, Any]], tricode: Any) -> TeamStateOut | None:
    view = public_state(lookup_state(states, tricode))
    return None if view is None else TeamStateOut(**view)


def sync_ats(league: str, now: datetime | None = None) -> AtsSyncResult:
    """Rebuild one league's team-state rows. Upsert on team_abbr, then drop the stale game-log cache."""

    if league == "nba":
        rows = fetch_team_states(now)
        _write_team_state(rows)
    elif league == "nfl":
        rows = fetch_nfl_team_states(now)
        _write_nfl_state(rows)
    else:
        raise RadarStoreError(f"unknown ats league {league}")
    clear_log_cache(league)
    return AtsSyncResult(
        status="ok",
        league=league,
        teams_updated=len(rows),
        synced_at=str(rows[0]["updated_at"]),
    )


def just_turned_final(slate: list[dict[str, Any]], saved: dict[str, dict[str, Any]]) -> bool:
    """True when a game on this slate was live on the previous tick and is final now."""

    for game in slate:
        if int(game.get("gameStatus") or 0) != 3:
            continue
        previous = saved.get(str(game.get("gameId") or "")) or {}
        if int(previous.get("game_status") or 0) == 2:
            return True
    return False


def _refresh_nba_ats_if_final(slate: list[dict[str, Any]], saved: dict[str, dict[str, Any]]) -> None:
    if not just_turned_final(slate, saved):
        return
    try:
        sync_ats("nba")
    except Exception as exc:
        logger.exception("nba ats sync after final failed: %s", exc)


def radar_freshness(now: datetime) -> dict[str, Any]:
    """Dead-man's switch. A tick older than five minutes, or no tick at all, is stale."""

    try:
        last = _latest_tick_at()
    except RadarStoreError as exc:
        logger.warning("radar health read failed: %s", exc)
        return {"status": "stale", "last_tick_at": None, "age_seconds": None}
    return freshness_report(last, now)


def freshness_report(last: datetime | None, now: datetime) -> dict[str, Any]:
    if last is None:
        return {"status": "stale", "last_tick_at": None, "age_seconds": None}
    age = int((now - last).total_seconds())
    return {
        "status": "ok" if age <= FRESH_SECONDS else "stale",
        "last_tick_at": last.isoformat(),
        "age_seconds": age,
    }


def _latest_tick_at() -> datetime | None:
    stamps = [
        _latest_stamp("radar_games", "updated_at"),
        _latest_stamp("radar_snapshots", "captured_at"),
    ]
    found = [stamp for stamp in stamps if stamp is not None]
    return max(found) if found else None


def _latest_stamp(table: str, column: str) -> datetime | None:
    rows = _rows(
        _execute(_client().table(table).select(column).order(column, desc=True).limit(1))
    )
    if not rows:
        return None
    return _parse_ts(rows[0].get(column))


def _write_team_state(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise RadarStoreError("team state sync produced no rows")
    client = _client()
    _execute(client.table("nba_team_state").upsert(rows, on_conflict="team_abbr"))
    keep = {str(row["team_abbr"]) for row in rows}
    for saved in _rows(_execute(client.table("nba_team_state").select("team_abbr"))):
        abbr = str(saved.get("team_abbr") or "")
        if abbr and abbr not in keep:
            _execute(client.table("nba_team_state").delete().eq("team_abbr", abbr))


def _write_games(rows: list[dict[str, Any]], keep_ids: list[str]) -> None:
    client = _client()
    if rows:
        _upsert_tolerant(client, rows)
    for game_id, row in _saved_lines().items():
        if game_id not in set(keep_ids):
            _execute(client.table("radar_games").delete().eq("game_id", row["game_id"]))


def _safe_kalshi_books() -> dict[tuple[Any, frozenset[str]], GameBook]:
    try:
        return fetch_nba_books()
    except Exception as exc:
        logger.warning("kalshi nba books failed: %s", exc)
        return {}


def _kalshi_result(pending: Any) -> dict[tuple[Any, frozenset[str]], GameBook]:
    try:
        books = pending.result()
    except Exception as exc:
        logger.warning("kalshi nba books failed: %s", exc)
        return {}
    return books if isinstance(books, dict) else {}


def _with_quote(row: dict[str, Any], quote: dict[str, Any]) -> dict[str, Any]:
    if not quote:
        return row
    usable = {key: value for key, value in quote.items() if key != "kalshi_open_interest" or value is not None}
    return {**row, **usable}


def _alert_quote(quote: dict[str, Any]) -> dict[str, Any]:
    """Alerts keep the live book. Opening asks and open interest stay on the game and the snapshot."""

    return {key: quote[key] for key in KALSHI_KEYS if key in quote}


def _game_write_row(row: dict[str, Any], quote: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    """Live book plus a pre-game ask that, once written, stays on the game row."""

    priced = _with_quote(row, quote)
    body = {key: value for key, value in priced.items() if key not in SHOOTING_KEYS}
    body.update(_shooting_fields(priced))
    body.update(_locked_open_asks(previous, quote, int(priced.get("game_status") or 0)))
    return body


def _snapshot_row(
    row: dict[str, Any],
    moment: datetime,
    quote: dict[str, Any],
    previous: dict[str, Any] | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "game_id": row["game_id"],
        "away_score": row["away_score"],
        "home_score": row["home_score"],
        "period": row["period"],
        "clock": row["clock"],
        "captured_at": moment.isoformat(),
        **_alert_quote(quote),
    }
    if quote.get("kalshi_open_interest") is not None:
        payload["kalshi_open_interest"] = quote["kalshi_open_interest"]
    payload.update(_locked_open_asks(previous, quote, int(row.get("game_status") or 0)))
    payload.update(_shooting_fields(row))
    return payload


def _locked_open_asks(previous: dict[str, Any] | None, quote: dict[str, Any], status: int) -> dict[str, int]:
    """Keep a saved pre-game ask. Fill one only while the game is still scheduled."""

    locked: dict[str, int] = {}
    saved = previous or {}
    for side in ("home", "away"):
        key = f"kalshi_open_{side}_ask"
        already = _optional_int(saved.get(key))
        if already is not None:
            locked[key] = already
            continue
        if status != 1:
            continue
        ask = _optional_int(quote.get(f"kalshi_{side}_ask"))
        if ask is not None:
            locked[key] = ask
    return locked


def _shooting_fields(row: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for key in SHOOTING_KEYS:
        value = str(row.get(key) or "").strip()
        if value:
            found[key] = value
    return found


def _kept_shooting(previous: dict[str, Any], game: dict[str, Any], stored: str, slate: str) -> str:
    saved = str(previous.get(stored) or "").strip()
    if saved:
        return saved
    return str(game.get(slate) or "").strip()


def _shooting_from_block(block: dict[str, Any]) -> tuple[str, str]:
    statistics = {
        str(item.get("name")): item
        for item in (block.get("statistics") or [])
        if isinstance(item, dict) and item.get("name")
    }
    return _shooting_pair(statistics)


def _shooting_pair(statistics: dict[str, Any]) -> tuple[str, str]:
    return _made_attempted(statistics.get(FG_STAT)), _made_attempted(statistics.get(FT_STAT))


def _made_attempted(stat: Any) -> str:
    display = str(stat.get("displayValue") or "") if isinstance(stat, dict) else ""
    made, separator, attempted = display.partition("-")
    if not separator or not made.isdigit() or not attempted.isdigit():
        return ""
    return display


def _live_alerts(client: Any, now: datetime) -> list[dict[str, Any]]:
    base = "game_id,rule_type,headline,context_line,created_at,expires_at"
    priced = f"{base},kalshi_home_bid,kalshi_home_ask,kalshi_away_bid,kalshi_away_ask"
    try:
        return _rows(_execute(client.table("radar_alerts").select(priced).gt("expires_at", now.isoformat())))
    except RadarStoreError as exc:
        if not _missing_receipt_columns(exc):
            raise
        logger.warning("kalshi alert columns missing; live board omits the stamped price")
        return _rows(_execute(client.table("radar_alerts").select(base).gt("expires_at", now.isoformat())))


def _insert_tolerant(table: str, row: dict[str, Any]) -> None:
    """Write the row. Drop new columns, then Kalshi columns, then receipt columns, if a migration is pending."""

    attempt = dict(row)
    dropped: list[str] = []
    while True:
        try:
            _execute(_client().table(table).insert(attempt))
            return
        except RadarStoreError as exc:
            if not _missing_receipt_columns(exc):
                raise
            if "enrichment" not in dropped and any(key in attempt for key in ENRICHMENT_KEYS):
                attempt = {key: value for key, value in attempt.items() if key not in ENRICHMENT_KEYS}
                dropped.append("enrichment")
                logger.warning("%s enrichment columns missing; wrote the row without them", table)
                continue
            if "kalshi" not in dropped and any(key in attempt for key in KALSHI_KEYS):
                attempt = {key: value for key, value in attempt.items() if key not in KALSHI_KEYS}
                dropped.append("kalshi")
                logger.warning("%s kalshi columns missing; wrote the row without them", table)
                continue
            if "receipt" not in dropped and table == "radar_alerts":
                attempt = {key: value for key, value in row.items() if key in ALERT_BASE}
                dropped.append("receipt")
                logger.warning("radar alert receipt columns missing; wrote the alert without them")
                continue
            raise


def _upsert_tolerant(client: Any, rows: list[dict[str, Any]]) -> None:
    attempt = rows
    dropped: list[str] = []
    while True:
        try:
            _execute(client.table("radar_games").upsert(attempt, on_conflict="game_id"))
            return
        except RadarStoreError as exc:
            if not _missing_receipt_columns(exc):
                raise
            if "enrichment" not in dropped:
                attempt = [_without(row, ENRICHMENT_KEYS) for row in rows]
                dropped.append("enrichment")
                logger.warning("radar game enrichment columns missing; wrote the slate without them")
                continue
            if "kalshi" not in dropped:
                attempt = [_without(row, KALSHI_KEYS) for row in attempt]
                dropped.append("kalshi")
                logger.warning("radar game kalshi columns missing; wrote the slate without them")
                continue
            raise


def _without(row: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in keys}


def _slate_date(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = _parse_ts(value)
    if parsed is None:
        return None
    return parsed.astimezone(EASTERN).date().isoformat()


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _client() -> Any:
    try:
        from db.client import get_client

        return get_client()
    except Exception as exc:
        raise RadarStoreError("supabase client is not configured") from exc


def _execute(query: Any) -> Any:
    try:
        return query.execute()
    except RadarStoreError:
        raise
    except Exception as exc:
        raise RadarStoreError(str(exc)) from exc


def _rows(response: Any) -> list[dict[str, Any]]:
    data = getattr(response, "data", None)
    if data is None:
        return []
    if not isinstance(data, list):
        raise RadarStoreError("unexpected supabase payload")
    return [row for row in data if isinstance(row, dict)]


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed
