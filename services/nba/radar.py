"""NBA Live Radar. One tick writes today's slate; the board read never calls a provider.

Live data comes from ESPN's public site API. The NBA CDN blocks Cloud Run with an Akamai 403.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from services.nba.ats_log import clear_log_cache
from services.nba.deadball import (
    ENTRY_WINDOWS,
    MAKER_FEE_MULTIPLIER,
    SUB_60,
    TIER_1,
    EntrySignal,
    SentMark,
    alert_tier,
    clock_seconds,
    deadball_window,
    format_entry,
    format_final,
    grade_outcome,
    near_tip,
    needs_final_grade,
    next_entry_key,
    parse_summary_sides,
    qualify_side,
    queue_depth,
    settlement,
)
from services.nba.kalshi_client import GameBook, fetch_nba_books, get_kalshi_orderbook, quote_for
from services.nba.kalshi_fees import FeeInputError, kalshi_fee
from services.nba.paper_trader import process_paper_trades, settle_paper_trades
from services.nba.radar_rules import ScoreSnapshot
from services.nba.radar_signals import receipt_stamp, signal_view
from services.nba.team_state import canonical_tricode, fetch_team_states, leaderboard_row, lookup_state, public_state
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
ALERT_SUMMARY_URL = "https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
REQUEST_TIMEOUT_SECONDS = 4.0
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
GRADE_KEYS = ("tier", "outcome", "max_bid_after")
ENRICHMENT_KEYS = (
    "kalshi_open_interest",
    "kalshi_open_home_ask",
    "kalshi_open_away_ask",
    "away_fg",
    "home_fg",
    "away_ft",
    "home_ft",
    "espn_state",
)
LINEUP_KEYS = (
    "home_starters_on_court",
    "away_starters_on_court",
    "home_3pt",
    "away_3pt",
)
SHOOTING_KEYS = ("away_fg", "home_fg", "away_ft", "home_ft")
NBA_SCOREBOARD_URL = "https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json"
NBA_BOXSCORE_URL = "https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{gid}.json"
NBA_LIVE_HEADERS = {
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
}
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
    games: int = 0
    live_games: int = 0
    alerts_created: int = 0
    alerts_sent: int = 0
    snapshots_written: int = 0
    games_processed: int = 0
    errors: int = 0
    tick_ms: int = 0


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
    logger.info(
        "radar tick tick_ms=%s games_processed=%s snapshots_written=%s alerts_sent=%s errors=%s",
        summary["tick_ms"],
        summary.get("games_processed", 0),
        summary.get("snapshots_written", 0),
        summary.get("alerts_sent", 0),
        summary.get("errors", 0),
    )
    return TickResult(**summary)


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


@router.get("/api/ledger")
def read_ledger() -> dict[str, Any]:
    """Settled TIER_1 receipts. Open alerts stay off this response."""

    try:
        return load_ledger()
    except RadarStoreError as exc:
        logger.error("radar ledger read failed: %s", exc)
        raise HTTPException(status_code=503, detail="radar store unavailable") from exc


def run_tick(now: datetime | None = None) -> dict[str, Any]:
    """Scoreboard first. Snapshots only for live and near-tip games. Alerts after the write."""

    moment = now or datetime.now(timezone.utc)
    errors = 0
    slate = _scoreboard()
    active = [game for game in slate if _tape_game(game, moment)]
    post = [game for game in slate if game.get("espnState") == "post"]
    if not active:
        pending = _finals_pending([str(game["gameId"]) for game in post]) if post else []
        if not pending:
            _settle_paper_finals(post)
            return _tick_body("idle", games=0, errors=errors)
        sent, grade_errors = _grade_finals(pending, {str(game["gameId"]): game for game in post})
        _settle_paper_finals(post)
        return _tick_body("ok", games=len(pending), games_processed=len(pending), alerts_sent=sent, errors=errors + grade_errors)

    errors = 0
    game_ids = [str(game["gameId"]) for game in active]
    with ThreadPoolExecutor(max_workers=2) as pool:
        books_job = pool.submit(_safe_kalshi_books)
        baseline_job = pool.submit(_load_baselines, game_ids)
        books = _kalshi_result(books_job)
        baselines = _baseline_result(baseline_job)
    try:
        saved = _saved_lines()
    except RadarStoreError as exc:
        logger.exception("radar saved slate unavailable: %s", exc)
        saved = {}
        errors += 1
    lines = _lines_for_missing(slate, saved)
    built: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for game in slate:
        try:
            built.append((_basic_row(game, saved.get(str(game["gameId"])), lines.get(str(game["gameId"])), moment), game))
        except Exception as exc:
            logger.exception("radar game skipped game_id=%s: %s", game.get("gameId"), exc)
            errors += 1
    rows = [row for row, _game in built]
    quotes: dict[str, dict[str, Any]] = {}
    snapshots: list[dict[str, Any]] = []
    taped: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row, game in built:
        if not _tape_game(game, moment):
            continue
        game_id = str(game["gameId"])
        try:
            quote = quote_for(books, row["away_team"], row["home_team"], game.get("gameDate"))
            quotes[game_id] = quote
            current = _game_write_row(row, quote, saved.get(game_id))
            snapshot = _snapshot_row(current, moment, quote, saved.get(game_id))
            snapshot["espn_state"] = str(game.get("espnState") or "") or None
            snapshots.append(snapshot)
            taped.append((game, current))
        except Exception as exc:
            logger.exception("radar snapshot skipped game_id=%s: %s", game_id, exc)
            errors += 1
    _attach_box_fields(snapshots, taped)
    written = _insert_snapshots(snapshots)
    sent = 0
    claimed: list[dict[str, Any]] = []
    try:
        sent += _send_entries(taped, baselines, moment, claimed)
        post_ids = [str(game["gameId"]) for game in post]
        graded, grade_errors = _grade_finals(_finals_pending(post_ids), {str(game["gameId"]): game for game in post})
        sent += graded
        errors += grade_errors
    except Exception as exc:
        logger.exception("radar alerts failed after snapshots: %s", exc)
        errors += 1
    _run_paper_tick(taped, claimed, moment)
    _settle_paper_finals(post)
    try:
        keep_ids = _games_to_keep(slate)
        _write_games(
            [_game_write_row(row, quotes.get(row["game_id"]) or {}, saved.get(row["game_id"])) for row in rows],
            keep_ids,
        )
        _refresh_nba_ats_if_final(slate, saved)
    except Exception as exc:
        logger.exception("radar slate write failed: %s", exc)
        errors += 1
    return _tick_body(
        "ok",
        games=len(active),
        live_games=sum(1 for game in active if game.get("espnState") == "in"),
        games_processed=len(taped),
        snapshots_written=written,
        alerts_sent=sent,
        errors=errors,
    )


def _run_paper_tick(
    taped: list[tuple[dict[str, Any], dict[str, Any]]],
    claimed: list[dict[str, Any]],
    moment: datetime,
) -> None:
    """Paper updates must never stop snapshot ingestion or Telegram alerts."""

    try:
        process_paper_trades(_paper_snapshots(taped, moment), claimed, _client())
    except Exception as exc:
        logger.exception("radar paper tick failed: %s", exc)


def _settle_paper_finals(games: list[dict[str, Any]]) -> None:
    """Settle paper rows for finished games. A paper error stays off the live grade path."""

    for game in games:
        game_id = str(game.get("gameId") or "")
        if not game_id:
            continue
        try:
            settle_paper_trades(game_id, _winning_team(game), _client())
        except Exception as exc:
            logger.exception("radar paper settle failed game_id=%s: %s", game_id, exc)


def _paper_snapshots(
    taped: list[tuple[dict[str, Any], dict[str, Any]]],
    moment: datetime,
) -> list[dict[str, Any]]:
    snapshots: list[dict[str, Any]] = []
    for _game, row in taped:
        snapshots.append(
            {
                "game_id": row["game_id"],
                "period": row.get("period"),
                "away_team": row.get("away_team"),
                "home_team": row.get("home_team"),
                "kalshi_away_bid": row.get("kalshi_away_bid"),
                "kalshi_away_ask": row.get("kalshi_away_ask"),
                "kalshi_home_bid": row.get("kalshi_home_bid"),
                "kalshi_home_ask": row.get("kalshi_home_ask"),
                "kalshi_open_away_ask": row.get("kalshi_open_away_ask"),
                "kalshi_open_home_ask": row.get("kalshi_open_home_ask"),
                "away_starters_on_court": row.get("away_starters_on_court"),
                "home_starters_on_court": row.get("home_starters_on_court"),
                "away_3pt": row.get("away_3pt"),
                "home_3pt": row.get("home_3pt"),
                "captured_at": moment.isoformat(),
            }
        )
    return snapshots


def _winning_team(game: dict[str, Any]) -> str:
    away = str((game.get("awayTeam") or {}).get("teamTricode") or "")
    home = str((game.get("homeTeam") or {}).get("teamTricode") or "")
    away_score = int((game.get("awayTeam") or {}).get("score") or 0)
    home_score = int((game.get("homeTeam") or {}).get("score") or 0)
    if away_score > home_score:
        return away
    if home_score > away_score:
        return home
    return ""


def _tick_body(
    status: str,
    *,
    games: int,
    errors: int,
    live_games: int = 0,
    games_processed: int = 0,
    snapshots_written: int = 0,
    alerts_sent: int = 0,
) -> dict[str, Any]:
    return {
        "status": status,
        "games": games,
        "live_games": live_games,
        "games_processed": games_processed,
        "snapshots_written": snapshots_written,
        "alerts_sent": alerts_sent,
        "alerts_created": alerts_sent,
        "errors": errors,
    }


def _tape_game(game: dict[str, Any], moment: datetime) -> bool:
    state = str(game.get("espnState") or "")
    if state == "post":
        return False
    if state == "in":
        return True
    return near_tip(state, game.get("tipoff"), moment)


def _last_play(competition: dict[str, Any]) -> str:
    situation = competition.get("situation") if isinstance(competition.get("situation"), dict) else {}
    play = situation.get("lastPlay")
    if isinstance(play, dict):
        return str(play.get("text") or "")
    return str(play or "")


def _insert_snapshots(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    try:
        _insert_many("radar_snapshots", rows)
    except RadarStoreError as exc:
        logger.exception("radar snapshots failed: %s", exc)
        return 0
    return len(rows)


def _insert_many(table: str, rows: list[dict[str, Any]]) -> None:
    attempt = rows
    dropped: list[str] = []
    while True:
        try:
            _execute(_client().table(table).insert(attempt))
            return
        except RadarStoreError as exc:
            if not _missing_receipt_columns(exc):
                raise
            if "enrichment" not in dropped:
                attempt = [_without(row, ENRICHMENT_KEYS) for row in rows]
                dropped.append("enrichment")
                logger.warning("%s enrichment columns missing; wrote the rows without them", table)
                continue
            if "lineup" not in dropped:
                attempt = [_without(row, LINEUP_KEYS) for row in attempt]
                dropped.append("lineup")
                logger.warning("%s lineup columns missing; wrote the rows without them", table)
                continue
            if "kalshi" not in dropped:
                attempt = [_without(row, KALSHI_KEYS) for row in attempt]
                dropped.append("kalshi")
                logger.warning("%s kalshi columns missing; wrote the rows without them", table)
                continue
            raise


def _load_baselines(game_ids: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
    if not game_ids:
        return {}
    try:
        rows = _rpc("get_radar_baselines", {"p_game_ids": game_ids})
    except RadarStoreError as exc:
        logger.warning("radar baselines unavailable: %s", exc)
        return {}
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(str(row.get("game_id") or ""), {})[str(row.get("row_kind") or "")] = row
    return found


def _baseline_result(pending: Any) -> dict[str, dict[str, dict[str, Any]]]:
    try:
        loaded = pending.result()
    except Exception as exc:
        logger.warning("radar baselines failed: %s", exc)
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _sent_marks(game_ids: list[str]) -> list[SentMark]:
    if not game_ids:
        return []
    rows = _rows(
        _execute(
            _client()
            .table("radar_alerts_sent")
            .select("alert_key,game_id,window_type,team,entry_ask,close_ask,sent_at")
            .in_("game_id", game_ids)
        )
    )
    return [
        SentMark(
            alert_key=str(row.get("alert_key") or ""),
            game_id=str(row.get("game_id") or ""),
            team=str(row.get("team") or ""),
            entry_ask=_optional_int(row.get("entry_ask")),
            window_type=str(row.get("window_type") or ""),
            close_ask=_optional_int(row.get("close_ask")),
            sent_at=_parse_ts(row.get("sent_at")),
        )
        for row in rows
    ]


def _finals_pending(game_ids: list[str]) -> list[str]:
    if not game_ids:
        return []
    try:
        marks = _sent_marks(game_ids)
    except RadarStoreError as exc:
        logger.warning("radar dedupe read failed: %s", exc)
        return []
    return [game_id for game_id in dict.fromkeys(game_ids) if needs_final_grade(marks, game_id)]


def _send_entries(
    taped: list[tuple[dict[str, Any], dict[str, Any]]],
    baselines: dict[str, dict[str, dict[str, Any]]],
    moment: datetime,
    claimed: list[dict[str, Any]] | None = None,
) -> int:
    game_ids = [str(game["gameId"]) for game, _row in taped]
    try:
        marks = _sent_marks(game_ids)
    except RadarStoreError as exc:
        logger.warning("radar dedupe read failed: %s", exc)
        return 0
    ready: list[tuple[dict[str, Any], dict[str, Any], str, EntrySignal, str, str, str]] = []
    for game, row in taped:
        game_id = str(game["gameId"])
        latest = (baselines.get(game_id) or {}).get("latest") or {}
        window = deadball_window(
            status_name=str(game.get("statusName") or ""),
            period=int(game.get("period") or 0),
            clock_seconds_value=_clock_value(game.get("clockSeconds")),
            espn_state=str(game.get("espnState") or ""),
            completed=bool(game.get("completed")),
            last_play=str(game.get("lastPlay") or ""),
            previous_period=_optional_int(latest.get("period")),
            previous_clock=None if latest.get("clock") is None else str(latest.get("clock")),
            clock_text=str(game.get("gameClock") or ""),
        )
        if window not in ENTRY_WINDOWS:
            continue
        close = (baselines.get(game_id) or {}).get("close") or {}
        for side in ("away", "home"):
            signal = _entry_signal(side, row, close)
            if signal is None:
                continue
            team = str(row[f"{side}_team"])
            opponent = str(row["home_team" if side == "away" else "away_team"])
            alert_key = next_entry_key(marks, game_id, team, signal.entry_ask)
            if alert_key is None:
                continue
            ready.append((game, row, window, signal, alert_key, team, opponent))
    summaries = _alert_summaries(ready)
    sent = 0
    for game, row, window, signal, alert_key, team, opponent in ready:
        parsed = summaries.get(str(game["gameId"]))
        result = _dispatch_entry(row, window, signal, alert_key, team, opponent, parsed, moment, claimed)
        if result == "skipped":
            continue
        marks.append(SentMark(alert_key, str(game["gameId"]), team, signal.entry_ask, window, signal.close_ask, moment))
        if result == "sent":
            sent += 1
    return sent


def _dispatch_entry(
    row: dict[str, Any],
    window: str,
    signal: EntrySignal,
    alert_key: str,
    team: str,
    opponent: str,
    parsed: dict[str, Any] | None,
    moment: datetime,
    claimed: list[dict[str, Any]] | None = None,
) -> str:
    """Claim the receipt first. Telegram for TIER_1 happens only after that insert succeeds."""

    tier = alert_tier(signal.close_ask)
    game_id = str(row["game_id"])
    logged = _record_sent(
        game_id=game_id,
        alert_key=alert_key,
        window_type=window,
        team=team,
        close_ask=signal.close_ask,
        entry_ask=signal.entry_ask,
        maker_bid=signal.maker_bid,
        moment=moment,
        tier=tier,
    )
    if not logged:
        return "skipped"
    if claimed is not None:
        claimed.append(
            {
                "game_id": game_id,
                "team": team,
                "tier": tier,
                "window_type": window,
                "entry_ask": signal.entry_ask,
                "entry_bid": signal.entry_bid,
                "maker_bid": signal.maker_bid,
                "signal_period": int(row.get("period") or 0),
                "signal_at": moment.isoformat(),
            }
        )
    if tier == SUB_60:
        logger.info("radar sub_60 logged key=%s", alert_key)
        return "logged"
    side = "away" if team == str(row.get("away_team") or "") else "home"
    ticker = str(row.get(f"kalshi_{side}_ticker") or "")
    depth = _orderbook_depth(ticker, signal.maker_bid)
    text = format_entry(
        window=window,
        away=str(row["away_team"]),
        away_score=int(row["away_score"]),
        home=str(row["home_team"]),
        home_score=int(row["home_score"]),
        team=team,
        opponent=opponent,
        signal=signal,
        team_line=None if parsed is None else parsed.get(team),
        opp_line=None if parsed is None else parsed.get(opponent),
        depth=depth,
        wave=2 if alert_key.endswith(":2") else None,
    )
    if not _send_telegram(text):
        logger.warning("radar telegram failed after claim key=%s", alert_key)
        return "skipped"
    return "sent"


def _orderbook_depth(ticker: str, maker_bid: int) -> tuple[int, int] | None:
    try:
        return queue_depth(get_kalshi_orderbook(ticker), maker_bid)
    except Exception as exc:
        logger.warning("radar orderbook skipped ticker=%s: %s", ticker, exc)
        return None


def _entry_signal(side: str, row: dict[str, Any], close: dict[str, Any]) -> EntrySignal | None:
    entry_ask = _optional_int(row.get(f"kalshi_{side}_ask"))
    entry_bid = _optional_int(row.get(f"kalshi_{side}_bid"))
    close_ask = _optional_int(close.get(f"kalshi_{side}_ask"))
    qualified = qualify_side(
        close_ask=close_ask,
        entry_ask=entry_ask,
        entry_bid=entry_bid,
        open_interest=_optional_int(row.get("kalshi_open_interest")),
    )
    if qualified is None or entry_ask is None or entry_bid is None or close_ask is None:
        return None
    maker, spread, drop, interest = qualified
    return EntrySignal(
        team=str(row[f"{side}_team"]),
        close_ask=close_ask,
        entry_ask=entry_ask,
        entry_bid=entry_bid,
        maker_bid=maker,
        spread=spread,
        drop=drop,
        open_interest=interest,
    )


def _alert_summaries(
    ready: list[tuple[dict[str, Any], dict[str, Any], str, EntrySignal, str, str, str]],
) -> dict[str, dict[str, Any] | None]:
    periods = {str(game["gameId"]): int(game.get("period") or 0) for game, *_rest in ready}

    def load(game_id: str) -> tuple[str, dict[str, Any] | None]:
        try:
            with httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS)) as client:
                payload = _get_json(client, ALERT_SUMMARY_URL, {"event": game_id}, retry=True)
        except Exception as exc:
            logger.warning("radar alert summary failed game_id=%s: %s", game_id, exc)
            return game_id, None
        return game_id, parse_summary_sides(payload, periods.get(game_id, 0))

    found: dict[str, dict[str, Any] | None] = {}
    if not periods:
        return found
    with ThreadPoolExecutor(max_workers=4) as pool:
        for game_id, parsed in pool.map(load, list(periods)):
            found[game_id] = parsed
    return found


def _grade_finals(game_ids: list[str], games: dict[str, dict[str, Any]]) -> tuple[int, int]:
    if not game_ids:
        return 0, 0
    try:
        marks = _sent_marks(game_ids)
        baselines = _load_baselines(game_ids)
    except RadarStoreError as exc:
        logger.warning("radar grade read failed: %s", exc)
        return 0, 1
    sent = 0
    errors = 0
    for game_id in game_ids:
        if not needs_final_grade(marks, game_id):
            continue
        game = games.get(game_id)
        if game is None:
            continue
        entries = [mark for mark in marks if mark.game_id == game_id and mark.window_type != "FINAL"]
        audible = any(alert_tier(mark.close_ask) == TIER_1 for mark in entries if mark.close_ask is not None)
        try:
            text = _final_text(game, marks, baselines.get(game_id) or {})
        except Exception as exc:
            logger.exception("radar final grade failed game_id=%s: %s", game_id, exc)
            errors += 1
            continue
        if not _write_entry_grades(game, entries):
            errors += 1
            continue
        if not _record_sent(game_id, f"{game_id}:FINAL", "FINAL", "FINAL", None, None, None, datetime.now(timezone.utc)):
            errors += 1
            continue
        if audible and not _send_telegram(text):
            logger.warning("radar final telegram failed after claim game_id=%s", game_id)
            errors += 1
            continue
        if audible:
            sent += 1
    return sent, errors


def _final_text(game: dict[str, Any], marks: list[SentMark], baseline: dict[str, dict[str, Any]]) -> str:
    away = str((game.get("awayTeam") or {}).get("teamTricode") or "")
    home = str((game.get("homeTeam") or {}).get("teamTricode") or "")
    away_score = int((game.get("awayTeam") or {}).get("score") or 0)
    home_score = int((game.get("homeTeam") or {}).get("score") or 0)
    peak = baseline.get("peak") or {}
    game_id = str(game.get("gameId") or "")
    grades: list[tuple[str, int | None, int | None, str]] = []
    seen: set[str] = set()
    for mark in marks:
        if mark.game_id != game_id or mark.window_type == "FINAL" or mark.team in seen:
            continue
        seen.add(mark.team)
        bid_key = "kalshi_away_bid" if mark.team == away else "kalshi_home_bid"
        grades.append((mark.team, mark.entry_ask, _optional_int(peak.get(bid_key)), settlement(mark.team, away, away_score, home, home_score)))
    return format_final(away=away, away_score=away_score, home=home, home_score=home_score, grades=grades)


def _write_entry_grades(game: dict[str, Any], entries: list[SentMark]) -> bool:
    """Stamp WON/LOST and the post-alert bid high on every entry row for this game."""

    away = str((game.get("awayTeam") or {}).get("teamTricode") or "")
    home = str((game.get("homeTeam") or {}).get("teamTricode") or "")
    away_score = int((game.get("awayTeam") or {}).get("score") or 0)
    home_score = int((game.get("homeTeam") or {}).get("score") or 0)
    game_id = str(game.get("gameId") or "")
    for mark in entries:
        outcome = grade_outcome(mark.team, away, away_score, home, home_score)
        max_bid = _max_bid_after(game_id, mark.team, away, mark.sent_at)
        payload = {"outcome": outcome, "max_bid_after": max_bid}
        try:
            _execute(_client().table("radar_alerts_sent").update(payload).eq("alert_key", mark.alert_key))
        except RadarStoreError as exc:
            logger.warning("radar grade write failed key=%s: %s", mark.alert_key, exc)
            return False
    return True


def _max_bid_after(game_id: str, team: str, away: str, sent_at: datetime | None) -> int | None:
    """Highest live bid on radar_snapshots after this alert. A miss leaves the column null."""

    if sent_at is None or not game_id or not team:
        return None
    column = "kalshi_away_bid" if team == away else "kalshi_home_bid"
    try:
        rows = _rows(
            _execute(
                _client()
                .table("radar_snapshots")
                .select(column)
                .eq("game_id", game_id)
                .gt("captured_at", sent_at.isoformat())
                .not_.is_(column, "null")
                .order(column, desc=True)
                .limit(1)
            )
        )
    except RadarStoreError as exc:
        logger.warning("radar max bid read failed game_id=%s: %s", game_id, exc)
        return None
    if not rows:
        return None
    return _optional_int(rows[0].get(column))


def _record_sent(
    game_id: str,
    alert_key: str,
    window_type: str,
    team: str,
    close_ask: int | None,
    entry_ask: int | None,
    maker_bid: int | None,
    moment: datetime,
    tier: str | None = None,
) -> bool:
    payload: dict[str, Any] = {
        "alert_key": alert_key,
        "game_id": game_id,
        "window_type": window_type,
        "team": team,
        "close_ask": close_ask,
        "entry_ask": entry_ask,
        "maker_bid": maker_bid,
        "sent_at": moment.isoformat(),
    }
    if tier is not None:
        payload["tier"] = tier
    attempt = payload
    dropped = False
    while True:
        try:
            _execute(_client().table("radar_alerts_sent").insert(attempt))
            return True
        except RadarStoreError as exc:
            if not dropped and _missing_receipt_columns(exc) and any(key in attempt for key in GRADE_KEYS):
                attempt = {key: value for key, value in attempt.items() if key not in GRADE_KEYS}
                dropped = True
                logger.warning("radar_alerts_sent grade columns missing; wrote the receipt without them")
                continue
            logger.warning("radar alert receipt failed key=%s: %s", alert_key, exc)
            return False


def _send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        logger.warning("telegram credentials missing; alert kept off the wire")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS)) as client:
            for attempt in range(2):
                response = client.post(url, json={"chat_id": chat, "text": text})
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt == 0:
                        time.sleep(0.25)
                        continue
                if response.status_code >= 400:
                    logger.warning("telegram send failed status=%s", response.status_code)
                    return False
                return True
    except Exception as exc:
        logger.warning("telegram send failed: %s", exc)
        return False
    return False


def _rpc(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    from config import settings

    key = settings.supabase_key or ""
    if not key_is_service_role(key):
        raise RadarStoreError("SUPABASE_KEY must be the service_role key")
    base = str(settings.supabase_url or "").rstrip("/")
    if not base:
        raise RadarStoreError("supabase client is not configured")
    response = httpx.post(
        f"{base}/rest/v1/rpc/{name}",
        json=params,
        headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
    )
    if response.status_code >= 400:
        raise RadarStoreError(response.text)
    payload = response.json()
    if not isinstance(payload, list):
        raise RadarStoreError("rpc payload was not a list")
    return [row for row in payload if isinstance(row, dict)]


def key_is_service_role(key: str) -> bool:
    """True when the Supabase key's JWT role claim is service_role."""

    parts = (key or "").split(".")
    if len(parts) < 2:
        return False
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
    except Exception:
        return False
    return isinstance(payload, dict) and payload.get("role") == "service_role"


def load_ledger() -> dict[str, Any]:
    """Settled TIER_1 rows only. radar_alerts_sent has no matchup column, so that field is null."""

    rows = _rows(
        _execute(
            _client()
            .table("radar_alerts_sent")
            .select("sent_at,game_id,team,entry_ask,close_ask,maker_bid,max_bid_after,outcome")
            .eq("tier", TIER_1)
            .not_.is_("outcome", "null")
            .order("sent_at", desc=True)
        )
    )
    receipts: list[dict[str, Any]] = []
    nets: list[Decimal | None] = []
    fills: list[Decimal] = []
    gaps: list[Decimal] = []
    for row in rows:
        if row.get("outcome") is None:
            continue
        fill = _ledger_fill(row)
        net = _ledger_net_pnl(str(row.get("outcome") or ""), fill)
        entry = _optional_int(row.get("entry_ask"))
        close = _optional_int(row.get("close_ask"))
        if entry is not None and close is not None:
            gaps.append(Decimal(close - entry))
        if net is not None and fill is not None:
            nets.append(net)
            fills.append(Decimal(fill))
        else:
            nets.append(None)
        receipts.append(
            {
                "timestamp": _ledger_timestamp(row.get("sent_at")),
                "game_id": str(row.get("game_id") or ""),
                "matchup": None,
                "team": str(row.get("team") or ""),
                "entry_ask": entry,
                "close_ask": close,
                "max_bid_after": _optional_int(row.get("max_bid_after")),
                "outcome": str(row.get("outcome") or ""),
                "net_pnl": None if net is None else float(net),
            }
        )
    return {"summary": _ledger_summary(receipts, nets, fills, gaps), "receipts": receipts}


def _ledger_summary(
    receipts: list[dict[str, Any]],
    nets: list[Decimal | None],
    fills: list[Decimal],
    gaps: list[Decimal],
) -> dict[str, Any]:
    priced = [net for net in nets if net is not None]
    capital = sum(fills, Decimal(0))
    if priced and capital > 0:
        roi = float((sum(priced, Decimal(0)) / capital).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
    else:
        roi = None
    if gaps:
        average = float((sum(gaps, Decimal(0)) / Decimal(len(gaps))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    else:
        average = None
    return {
        "settled_count": len(receipts),
        "fee_adjusted_roi": roi,
        "avg_entry_vs_close": average,
        "max_drawdown": _max_drawdown(priced),
    }


def _max_drawdown(chronological_newest_first: list[Decimal]) -> float:
    equity = Decimal(0)
    peak = Decimal(0)
    drawdown = Decimal(0)
    for net in reversed(chronological_newest_first):
        equity += net
        if equity > peak:
            peak = equity
        drop = peak - equity
        if drop > drawdown:
            drawdown = drop
    return float(drawdown.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _ledger_fill(row: dict[str, Any]) -> int | None:
    fill = _optional_int(row.get("maker_bid"))
    if fill is None:
        return _optional_int(row.get("entry_ask"))
    return fill


def _ledger_net_pnl(outcome: str, fill: int | None) -> Decimal | None:
    """Cents of profit on one maker contract after the Kalshi maker fee. A loss settles at 0."""

    if fill is None or not 0 < fill < 100:
        return None
    try:
        fee_cents = kalshi_fee(Decimal(fill) / Decimal(100), 1, MAKER_FEE_MULTIPLIER) * Decimal(100)
    except FeeInputError:
        return None
    payout = Decimal(100) if outcome == "WON" else Decimal(0)
    return (payout - Decimal(fill) - fee_cents).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _ledger_timestamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    parsed = _parse_ts(value)
    if parsed is not None:
        return parsed.isoformat()
    if isinstance(value, str) and value:
        return value
    return None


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


def _get_json(
    client: httpx.Client,
    url: str,
    params: dict[str, str] | None = None,
    *,
    retry: bool = False,
) -> dict[str, Any]:
    try:
        response = _get_with_retry(client, url, params, retry=retry)
        payload = response.json()
    except Exception as exc:
        raise RadarFeedError("espn request failed") from exc
    if not isinstance(payload, dict):
        raise RadarFeedError("espn payload was not an object")
    return payload


def _get_with_retry(
    client: httpx.Client,
    url: str,
    params: dict[str, str] | None,
    *,
    retry: bool,
) -> httpx.Response:
    response = client.get(url, params=params)
    if retry and (response.status_code == 429 or response.status_code >= 500):
        time.sleep(0.25)
        response = client.get(url, params=params)
    response.raise_for_status()
    return response


def _scoreboard() -> list[dict[str, Any]]:
    try:
        with httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS)) as client:
            payload = _get_json(client, SCOREBOARD_URL, retry=True)
    except RadarFeedError:
        raise
    except Exception as exc:
        raise RadarFeedError("scoreboard request failed") from exc
    events = payload.get("events")
    if not isinstance(events, list):
        raise RadarFeedError("scoreboard payload has no events list")
    slate: list[dict[str, Any]] = []
    present_ids: list[str] = []
    for event in events:
        event_id = str(event.get("id")) if isinstance(event, dict) and event.get("id") else ""
        if event_id:
            present_ids.append(event_id)
        try:
            game = _event_game(event)
        except Exception as exc:
            logger.exception("radar event skipped: %s", exc)
            continue
        if game is not None:
            slate.append(game)
    _scoreboard.present_ids = present_ids  # type: ignore[attr-defined]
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
    kind = status.get("type") if isinstance(status.get("type"), dict) else {}
    state = str(kind.get("state") or "").lower()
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
        "espnState": state,
        "statusName": str(kind.get("name") or ""),
        "completed": bool(kind.get("completed")),
        "clockSeconds": clock_seconds(str(status.get("displayClock") or "")),
        "lastPlay": _last_play(competition),
        "tipoff": _parse_ts(event.get("date") or competition.get("date")),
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
    """Dead-man's switch. A quiet slate with an old timestamp is idle, not stale."""

    try:
        last = _latest_tick_at()
    except RadarStoreError as exc:
        logger.warning("radar health read failed: %s", exc)
        return {"status": "stale", "last_tick_at": None, "age_seconds": None}
    report = freshness_report(last, now)
    if report["status"] != "stale" or last is None:
        return report
    if _slate_has_active(now) is False:
        return {**report, "status": "idle"}
    return report


def _slate_has_active(now: datetime) -> bool | None:
    """True when a game is live or within an hour of tip. None when the scoreboard cannot be read."""

    try:
        slate = _scoreboard()
    except RadarFeedError as exc:
        logger.warning("radar health scoreboard failed: %s", exc)
        return None
    return any(_tape_game(game, now) for game in slate)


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


def _clock_value(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def _games_to_keep(slate: list[dict[str, Any]]) -> list[str]:
    """Ids the scoreboard named. A failed parse stays. An omitted id can be deleted."""

    present = getattr(_scoreboard, "present_ids", None)
    if present is None:
        present = [str(game["gameId"]) for game in slate if game.get("gameId")]
    return list(dict.fromkeys(str(game_id) for game_id in present if str(game_id)))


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
        "espn_state": str(row.get("espn_state") or "") or None,
        **_alert_quote(quote),
    }
    if quote.get("kalshi_open_interest") is not None:
        payload["kalshi_open_interest"] = quote["kalshi_open_interest"]
    payload.update(_locked_open_asks(previous, quote, int(row.get("game_status") or 0)))
    payload.update(_shooting_fields(row))
    payload.update(_lineup_fields(row))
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


def _lineup_fields(row: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key in LINEUP_KEYS:
        if key in row:
            found[key] = row.get(key)
    return found


def snapshot_box_fields(payload: Any) -> dict[str, Any]:
    """Starters on court and 3PT made-attempted from one NBA live box score. Missing fields stay None."""

    empty = {key: None for key in LINEUP_KEYS}
    game = payload.get("game") if isinstance(payload, dict) else None
    if not isinstance(game, dict):
        return empty
    home_starters, home_3pt = _team_box_fields(game.get("homeTeam"))
    away_starters, away_3pt = _team_box_fields(game.get("awayTeam"))
    return {
        "home_starters_on_court": home_starters,
        "away_starters_on_court": away_starters,
        "home_3pt": home_3pt,
        "away_3pt": away_3pt,
    }


def _team_box_fields(team: Any) -> tuple[int | None, str | None]:
    if not isinstance(team, dict):
        return None, None
    players = team.get("players")
    starters: int | None = None
    if isinstance(players, list) and players:
        count = 0
        seen = False
        malformed = False
        for player in players:
            if not isinstance(player, dict):
                malformed = True
                break
            if "starter" not in player or "oncourt" not in player:
                malformed = True
                break
            seen = True
            if str(player.get("starter")) == "1" and str(player.get("oncourt")) == "1":
                count += 1
        if seen and not malformed:
            starters = count
    stats = team.get("statistics") if isinstance(team.get("statistics"), dict) else {}
    made = _optional_int(stats.get("threePointersMade"))
    attempted = _optional_int(stats.get("threePointersAttempted"))
    three = f"{made}-{attempted}" if made is not None and attempted is not None else None
    return starters, three


def _attach_box_fields(
    snapshots: list[dict[str, Any]],
    taped: list[tuple[dict[str, Any], dict[str, Any]]],
) -> None:
    """Copy live box-score fields onto the snapshot and the paper-trader row. A miss leaves them null."""

    fields = _live_box_fields(taped)
    by_game = {str(row.get("game_id") or ""): row for _game, row in taped}
    for snapshot in snapshots:
        game_id = str(snapshot.get("game_id") or "")
        extra = fields.get(game_id) or {key: None for key in LINEUP_KEYS}
        snapshot.update(extra)
        current = by_game.get(game_id)
        if current is not None:
            current.update(extra)


def _live_box_fields(taped: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    if not taped:
        return {}
    try:
        mapping = _nba_game_ids(taped)
    except Exception as exc:
        logger.warning("radar nba scoreboard skipped: %s", exc)
        mapping = {}
    found: dict[str, dict[str, Any]] = {}

    def load(game_id: str, nba_id: str | None) -> tuple[str, dict[str, Any]]:
        if not nba_id:
            return game_id, {key: None for key in LINEUP_KEYS}
        try:
            with httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS), headers=NBA_LIVE_HEADERS) as client:
                payload = _get_json(client, NBA_BOXSCORE_URL.format(gid=nba_id))
            return game_id, snapshot_box_fields(payload)
        except Exception as exc:
            logger.warning("radar nba boxscore skipped game_id=%s: %s", game_id, exc)
            return game_id, {key: None for key in LINEUP_KEYS}

    with ThreadPoolExecutor(max_workers=BOX_WORKERS) as pool:
        jobs = []
        for game, row in taped:
            game_id = str(game.get("gameId") or row.get("game_id") or "")
            jobs.append(pool.submit(load, game_id, mapping.get(game_id)))
        for job in jobs:
            try:
                game_id, extra = job.result()
            except Exception as exc:
                logger.warning("radar nba boxscore worker failed: %s", exc)
                continue
            found[game_id] = extra
    return found


def _nba_game_ids(taped: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, str]:
    with httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS), headers=NBA_LIVE_HEADERS) as client:
        payload = _get_json(client, NBA_SCOREBOARD_URL)
    games = ((payload.get("scoreboard") or {}) if isinstance(payload.get("scoreboard"), dict) else {}).get("games")
    if not isinstance(games, list):
        return {}
    index: dict[tuple[str, str], str] = {}
    for game in games:
        if not isinstance(game, dict):
            continue
        away = canonical_tricode(str((game.get("awayTeam") or {}).get("teamTricode") or ""))
        home = canonical_tricode(str((game.get("homeTeam") or {}).get("teamTricode") or ""))
        nba_id = str(game.get("gameId") or "")
        if away and home and nba_id:
            index[(away, home)] = nba_id
    mapped: dict[str, str] = {}
    for game, row in taped:
        game_id = str(game.get("gameId") or row.get("game_id") or "")
        away = canonical_tricode(str(row.get("away_team") or ""))
        home = canonical_tricode(str(row.get("home_team") or ""))
        nba_id = index.get((away, home))
        if game_id and nba_id:
            mapped[game_id] = nba_id
    return mapped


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
    from config import settings

    if not key_is_service_role(settings.supabase_key or ""):
        raise RadarStoreError("SUPABASE_KEY must be the service_role key")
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
