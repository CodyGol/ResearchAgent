"""On-demand finals plus one current-slate moneyline. No historical odds call and no retry."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from domain.sports import EventStatus, SportsEvent, ensure_utc
from services.nba import matchup_store
from services.nba.evaluate import ELO_VERSION, predict_upcoming
from services.nba.journal_sync import SyncError, drain_journals, live_sender
from services.nba.matchup_fetch import MatchupFetchResult, collect_matchup
from services.nba.matchup_store import SnapshotError, SnapshotSender
from services.nba.observation_source import read_only_mode, refresh_token, token_matches
from services.nba.odds_budget import allows_request, cooldown_left, last_remaining, read_runs
from services.nba.predictions import IndependentPrediction
from services.nba.prospective import (
    AppendLog,
    LedgerRun,
    build_observations,
    current_odds_url,
    slate_audit,
)
from services.nba.prospective import _match_odds
from services.nba.reliability import exclusive_lock, reconcile
from services.nba.results import CompletedGame, finals_from_league_schedule, load_result_file
from services.nba.schedule import parse_nba_schedule
from services.nba.slate import OBSERVATION_PATH, RESULTS_PATH, SCHEDULE_PATH

RUN_PATH = OBSERVATION_PATH.parent / "runs.jsonl"
CURSOR_PATH = OBSERVATION_PATH.parent / "supabase.cursor"
LOCK_PATH = OBSERVATION_PATH.parent / "collector.lock"
LEAGUE_ZONE = ZoneInfo("America/New_York")
GAMES_PAGE = "https://www.nba.com/games"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
MAX_FINAL_DAYS = 31
LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

GamesPage = Callable[[str], dict]
OddsFetch = Callable[[], tuple[list[object] | None, dict[str, object]]]
KalshiFetch = Callable[[list[SportsEvent]], tuple[dict, dict, dict, int]]
Acquire = Callable[[Path], object]
MatchupFetch = Callable[[datetime], MatchupFetchResult]


class RefreshPageError(RuntimeError):
    """The games page did not return a schedule. The odds request must not run."""


class RefreshSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    blocked: bool = False
    finals_added: int = 0
    games_priced: int = 0
    odds_credits_used: int = 0
    credits_remaining: int | None = None
    last_refreshed_at: str | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


def refresh_authorized(host: str | None, token: str | None) -> tuple[bool, int]:
    """Local mode: a configured token is required, and with none only a local caller may refresh.

    Read-only mode (``NBA_READ_SOURCE`` other than ``journal``): refresh is off unless
    ``NBA_REFRESH_TOKEN`` is set and matched. Every refusal is 403 and the host is not trusted.
    """

    if read_only_mode():
        return token_matches(token, refresh_token()), 403
    expected = (os.environ.get("NBA_REFRESH_TOKEN") or os.environ.get("SPORTS_INGEST_TOKEN") or "").strip()
    if expected:
        return token_matches(token, expected), 401
    return (host or "") in LOCAL_HOSTS, 403


def refresh_slate(
    *,
    now: datetime | None = None,
    observation_path: Path = OBSERVATION_PATH,
    run_path: Path = RUN_PATH,
    cursor_path: Path = CURSOR_PATH,
    lock_path: Path = LOCK_PATH,
    results_path: Path = RESULTS_PATH,
    schedule_path: Path = SCHEDULE_PATH,
    games_page: GamesPage | None = None,
    odds: OddsFetch | None = None,
    kalshi: KalshiFetch | None = None,
    sender: Callable[[str, bytes], str] | None = None,
    acquire: Acquire | None = None,
    upcoming: list[SportsEvent] | None = None,
    predictions: dict[str, IndependentPrediction] | None = None,
    matchup: MatchupFetch | None = None,
    matchup_path: Path | None = None,
    snapshot_sender: SnapshotSender | None = None,
    credit_floor: int | None = None,
    cooldown_seconds: int | None = None,
) -> RefreshSummary:
    """Append missing finals, spend at most one current-slate credit, then drain the journal.

    The credit is refused when it would leave fewer than the configured floor, or when any Odds request was made
    within the cooldown (a tick's capture counts). A refusal is `blocked`, spends nothing, and still drains.

    After pricing, fetch team stats and injuries and store them as snapshots. That step only adds warnings.
    """

    moment = ensure_utc(now or datetime.now(timezone.utc)).replace(microsecond=0)
    summary = RefreshSummary(ok=False, last_refreshed_at=moment.isoformat().replace("+00:00", "Z"))
    held = (acquire or exclusive_lock)(lock_path)
    if held is None:
        summary.blocked = True
        summary.last_refreshed_at = None
        summary.errors.append("collector lock is busy")
        return summary
    try:
        _refresh(
            summary,
            moment,
            observation_path=observation_path,
            run_path=run_path,
            cursor_path=cursor_path,
            results_path=results_path,
            schedule_path=schedule_path,
            games_page=games_page or live_games_page,
            odds=odds or live_odds,
            kalshi=kalshi or live_kalshi,
            sender=sender,
            upcoming=upcoming,
            predictions=predictions,
            credit_floor=credit_floor,
            cooldown_seconds=cooldown_seconds,
        )
        _store_matchup(summary, moment, matchup or live_matchup, matchup_path, snapshot_sender)
        return summary
    finally:
        close = getattr(held, "close", None)
        if callable(close):
            close()


def live_matchup(moment: datetime) -> MatchupFetchResult:
    return collect_matchup(moment)


def _store_matchup(
    summary: RefreshSummary,
    moment: datetime,
    fetch: MatchupFetch,
    path: Path | None,
    sender: SnapshotSender | None,
) -> None:
    """Fetch, store locally, then push the newest local snapshot of each kind. Never changes ``ok``."""

    try:
        found = fetch(moment)
    except Exception as exc:  # noqa: BLE001 - the matchup step must not block odds or Kalshi pricing
        summary.warnings.append(f"matchup snapshots were not fetched ({type(exc).__name__})")
        found = MatchupFetchResult()
    summary.warnings.extend(found.warnings)
    for snapshot in found.snapshots:
        try:
            matchup_store.append_local(snapshot, path)
        except OSError as exc:
            summary.warnings.append(f"matchup snapshot was not stored locally ({type(exc).__name__})")
    latest = [row for kind in (matchup_store.TEAM_STATS, matchup_store.INJURIES) if (row := matchup_store.latest_local(kind, path))]
    if not latest:
        return
    client = None
    try:
        active = sender
        if active is None:
            client, active = matchup_store.live_snapshot_sender()
        for row in latest:
            active(row)
    except SnapshotError as exc:
        summary.warnings.append(f"matchup snapshot sync failed: {exc}")
    finally:
        if client is not None:
            client.close()


def live_games_page(league_date: str) -> dict:
    import httpx

    from services.nba.games_page import page_props, schedule_document

    url = f"{GAMES_PAGE}?date={league_date}"
    if "historical" in url:
        raise RefreshPageError("refusing a historical games url")
    response = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True)
    if response.status_code != 200:
        raise RefreshPageError("games page request failed")
    try:
        document = schedule_document(page_props(response.text))
    except (TypeError, ValueError, KeyError) as exc:
        raise RefreshPageError("games page did not contain a schedule") from exc
    if not isinstance(document, dict):
        raise RefreshPageError("games page did not contain a schedule")
    return document


def live_odds() -> tuple[list[object] | None, dict[str, object]]:
    import httpx

    from config import settings
    from services.sports.odds_api import NBA_MARKETS, REGION

    url = current_odds_url()
    if "historical" in url:
        raise RuntimeError("refusing the historical odds endpoint")
    key = (settings.the_odds_api_key or "").strip()
    if not key:
        return None, {"requests_made": 0, "http_status": None, "error": "missing_odds_key"}
    requested_at = datetime.now(timezone.utc).replace(microsecond=0)
    response = httpx.get(
        url,
        params={"apiKey": key, "regions": REGION, "markets": NBA_MARKETS, "oddsFormat": "american"},
        timeout=30,
    )
    audit: dict[str, object] = {
        "requested_at": requested_at,
        "requests_made": 1,
        "http_status": response.status_code,
        "credits_remaining": _header_int(response.headers, "x-requests-remaining"),
        "credits_used": _header_int(response.headers, "x-requests-used"),
        "credits_last": _header_int(response.headers, "x-requests-last"),
    }
    if response.status_code != 200:
        return None, audit
    body = response.json()
    if not isinstance(body, list):
        return None, audit
    audit.update(slate_audit(body))
    return body, audit


def live_kalshi(events: list[SportsEvent]) -> tuple[dict, dict, dict, int]:
    from services.nba.kalshi_fetch import fetch_kalshi

    return fetch_kalshi(events, True)


def _refresh(
    summary: RefreshSummary,
    moment: datetime,
    *,
    observation_path: Path,
    run_path: Path,
    cursor_path: Path,
    results_path: Path,
    schedule_path: Path,
    games_page: GamesPage,
    odds: OddsFetch,
    kalshi: KalshiFetch,
    sender: Callable[[str, bytes], str] | None,
    upcoming: list[SportsEvent] | None,
    predictions: dict[str, IndependentPrediction] | None,
    credit_floor: int | None = None,
    cooldown_seconds: int | None = None,
) -> RefreshSummary:
    observations = AppendLog(observation_path)
    runs = AppendLog(run_path)
    bref = _bref(results_path)
    if bref is None:
        summary.errors.append("stored results file is unreadable")
        return summary
    try:
        stored = observations.observations()
    except (OSError, ValueError):
        summary.errors.append("observation journal is unreadable")
        return summary
    last = _last_result_date(bref, stored)
    if last is None:
        summary.errors.append("no stored result date")
        return summary
    yesterday = _league_yesterday(moment)
    days = _dates_after(last, yesterday)
    if len(days) > MAX_FINAL_DAYS:
        summary.errors.append("finals gap is longer than 31 days")
        return summary
    documents: list[dict] = []
    for day in days:
        try:
            document = games_page(day.isoformat())
        except RefreshPageError:
            summary.errors.append("games page request failed")
            return summary
        except Exception:
            summary.errors.append("games page request failed")
            return summary
        if not isinstance(document, dict):
            summary.errors.append("games page request failed")
            return summary
        documents.append(document)
    summary.finals_added = _append_finals(observations, stored, bref, documents, moment)

    try:
        url = current_odds_url()
    except RuntimeError:
        summary.errors.append("refusing the historical odds endpoint")
        _drain(summary, observation_path, run_path, cursor_path, sender)
        return summary
    if "historical" in url:
        summary.errors.append("refusing the historical odds endpoint")
        _drain(summary, observation_path, run_path, cursor_path, sender)
        return summary

    events = upcoming if upcoming is not None else _upcoming_events(schedule_path, moment, summary)
    if events is None:
        _drain(summary, observation_path, run_path, cursor_path, sender)
        return summary
    if not events:
        summary.warnings.append("no upcoming games; odds request was not sent")
        _drain(summary, observation_path, run_path, cursor_path, sender)
        summary.ok = not summary.errors
        return summary

    refusal = _budget_refusal(run_path, moment, credit_floor, cooldown_seconds)
    if refusal is not None:
        summary.blocked = True
        summary.errors.append(refusal)
        _drain(summary, observation_path, run_path, cursor_path, sender)
        return summary

    payload, audit = _one_odds(odds, summary)
    _apply_credits(summary, audit)
    if summary.errors:
        _append_run(runs, moment, audit)
        _drain(summary, observation_path, run_path, cursor_path, sender)
        return summary
    # The paid request is recorded before any step that can raise, so credit accounting survives a defect.
    _append_run(runs, moment, audit)
    matched = _matched(events, payload or [], moment)
    if not matched:
        summary.warnings.append("no upcoming games matched the odds slate")
    contracts: dict = {}
    books: dict = {}
    trades: dict = {}
    if matched and payload:
        try:
            contracts, books, trades, _requests = kalshi(matched)
        except Exception:
            summary.warnings.append("kalshi request failed")
            contracts, books, trades = {}, {}, {}
    supplied, model_warnings = _predictions(matched, moment, bref, predictions)
    summary.warnings.extend(model_warnings)
    rows = build_observations(matched, payload, supplied, contracts, books, trades, moment) if matched else []
    for row in rows:
        observations.append(row)
    summary.games_priced = len(
        {
            row.official_game_id
            for row in rows
            if row.kind == "sportsbook" and row.home_american is not None and row.away_american is not None
        }
    )
    _drain(summary, observation_path, run_path, cursor_path, sender)
    summary.ok = not summary.errors
    return summary


def _budget_refusal(run_path: Path, moment: datetime, floor: int | None, cooldown: int | None) -> str | None:
    """Why the manual credit may not be spent, or None. An unreadable ledger refuses: it must not read as empty."""

    if floor is None or cooldown is None:
        from config import settings

        floor = settings.odds_credit_floor if floor is None else floor
        cooldown = settings.nba_manual_refresh_cooldown_seconds if cooldown is None else cooldown
    try:
        runs = read_runs(run_path)
    except (OSError, ValueError):
        return "credit ledger is unreadable; no odds request was sent"
    if not allows_request(last_remaining(runs), floor):
        return f"odds credit floor reached ({floor} credits are kept); no odds request was sent"
    wait = cooldown_left(runs, moment, cooldown)
    if wait > 0:
        return f"an odds request was made recently; try again in {wait} seconds"
    return None


def _one_odds(odds: OddsFetch, summary: RefreshSummary) -> tuple[list[object] | None, dict[str, object]]:
    """The only call site for the odds provider. It runs once and is never retried."""

    requested_at = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        payload, audit = odds()
    except Exception:
        summary.errors.append("odds request failed")
        return None, {"requests_made": 1, "http_status": None, "requested_at": requested_at}
    if not isinstance(audit, dict):
        summary.errors.append("odds request failed")
        return None, {"requests_made": 1, "http_status": None, "requested_at": requested_at}
    audit.setdefault("requested_at", requested_at)
    made = int(audit.get("requests_made") or 0)
    status = audit.get("http_status")
    if audit.get("error") == "missing_odds_key":
        summary.errors.append("odds api key is not configured")
        return None, audit
    if made == 0:
        summary.errors.append("odds request was not sent")
        return None, audit
    if status != 200 or not isinstance(payload, list):
        summary.errors.append("odds request failed")
        return None, audit
    return payload, audit


def _append_finals(
    log: AppendLog,
    stored: list,
    bref: list[CompletedGame],
    documents: list[dict],
    moment: datetime,
) -> int:
    known = {(game.league_date.isoformat(), game.home_id, game.away_id) for game in bref}
    known_ids = {row.official_game_id for row in stored if row.kind == "outcome" and row.status == "final"}
    added = 0
    for document in documents:
        parsed = parse_nba_schedule(document)
        finals = finals_from_league_schedule(document).games
        fresh = [
            game
            for game in finals
            if game.source_key not in known_ids
            and (game.league_date.isoformat(), game.home_id, game.away_id) not in known
        ]
        ids = {game.source_key for game in fresh}
        events = [event for event in parsed.events if str(event.provider_ids.get("nba")) in ids]
        for row in reconcile(events, stored, fresh, moment):
            if row.kind != "outcome" or row.status != "final":
                continue
            if log.append(row) == "persisted":
                added += 1
                known.add((row.league_date, row.home_id, row.away_id))
                known_ids.add(row.official_game_id)
    return added


def _append_run(log: AppendLog, moment: datetime, audit: dict[str, object]) -> None:
    status = audit.get("http_status")
    log.append(
        LedgerRun(
            run_id=hashlib.sha256(f"{moment.isoformat()}|manual_refresh|{status}".encode()).hexdigest()[:32],
            observed_at=moment,
            endpoint=current_odds_url(),
            requests_made=int(audit.get("requests_made") or 0),
            http_status=status if isinstance(status, int) else None,
            credits_last=audit.get("credits_last") if isinstance(audit.get("credits_last"), int) else None,
            credits_used=audit.get("credits_used") if isinstance(audit.get("credits_used"), int) else None,
            credits_remaining=audit.get("credits_remaining") if isinstance(audit.get("credits_remaining"), int) else None,
            events_returned=int(audit.get("events_returned") or 0),
            books_seen=list(audit.get("books_seen") or []),
            events_with_both_sides=int(audit.get("events_with_both_sides") or 0),
            events_with_bookmaker_timestamp=int(audit.get("events_with_bookmaker_timestamp") or 0),
            historical_endpoint_called=False,
            mode="manual_refresh",
            requested_at=audit["requested_at"] if isinstance(audit.get("requested_at"), datetime) else None,
            attempt=1 if int(audit.get("requests_made") or 0) else None,
        )
    )


def _apply_credits(summary: RefreshSummary, audit: dict[str, object]) -> None:
    made = int(audit.get("requests_made") or 0)
    last = audit.get("credits_last")
    if isinstance(last, int):
        summary.odds_credits_used = last
    elif made:
        summary.odds_credits_used = 1
    remaining = audit.get("credits_remaining")
    summary.credits_remaining = remaining if isinstance(remaining, int) else None


def _drain(
    summary: RefreshSummary,
    observation_path: Path,
    run_path: Path,
    cursor_path: Path,
    sender: Callable[[str, bytes], str] | None,
) -> None:
    client = None
    active = sender
    try:
        if active is None:
            client, active = live_sender()
        drain_journals(
            observation_path=observation_path,
            run_path=run_path,
            cursor_path=cursor_path,
            sender=active,
            dry_run=False,
        )
    except SyncError:
        summary.errors.append("journal sync failed")
    finally:
        if client is not None:
            client.close()


def _predictions(
    events: list[SportsEvent],
    moment: datetime,
    results: list[CompletedGame],
    supplied: dict[str, IndependentPrediction] | None,
) -> tuple[dict[str, IndependentPrediction], list[str]]:
    """The champion Elo prediction for each event, keyed by official game id.

    History is every stored final that began before the event's tip, the same input the collector
    uses. A thin history yields an abstained prediction, which is stored as such. A ``ValueError``
    (invalid stored data for one game) skips that game and is named in the returned warnings. Any
    other error is a defect and propagates.
    """

    if supplied is not None:
        return supplied, []
    found: dict[str, IndependentPrediction] = {}
    warnings: list[str] = []
    for event in events:
        game_id = str(event.provider_ids.get("nba") or "")
        if not game_id:
            continue
        history = [game for game in results if game.start_time < event.start_time]
        try:
            issued = predict_upcoming(
                history,
                canonical_game_id=event.canonical_key or f"nba:{game_id}",
                home_id=event.home.id,
                away_id=event.away.id,
                league_date=event.game_date,
                start_time=event.start_time,
                predicted_at=moment,
            )
        except ValueError as exc:
            warnings.append(f"model estimate skipped for game {game_id}: {type(exc).__name__}: {exc}")
            continue
        elo = next((item for item in issued if item.model_version == ELO_VERSION), None)
        if elo is None:
            warnings.append(f"model estimate skipped for game {game_id}: {ELO_VERSION} was not produced")
            continue
        found[game_id] = elo
    return found, warnings


def _matched(events: list[SportsEvent], payload: list[object], moment: datetime) -> list[SportsEvent]:
    chosen: list[SportsEvent] = []
    for event in events:
        if event.status != EventStatus.SCHEDULED or ensure_utc(event.start_time) <= moment:
            continue
        found, _reason = _match_odds(payload, event)
        if found is not None:
            chosen.append(event)
    return chosen


def _upcoming_events(path: Path, moment: datetime, summary: RefreshSummary) -> list[SportsEvent] | None:
    if not path.exists():
        summary.errors.append("schedule snapshot is missing")
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        parsed = parse_nba_schedule(document)
    except (OSError, ValueError):
        summary.errors.append("schedule snapshot is unreadable")
        return None
    return [
        event
        for event in parsed.events
        if event.status == EventStatus.SCHEDULED and ensure_utc(event.start_time) > moment
    ]


def _bref(path: Path) -> list[CompletedGame] | None:
    if not path.exists():
        return []
    try:
        return load_result_file(path).games
    except (OSError, ValueError):
        return None


def _last_result_date(results: list[CompletedGame], rows) -> date | None:
    found = [game.league_date for game in results]
    for row in rows:
        if row.kind == "outcome" and row.status == "final" and row.league_date:
            found.append(date.fromisoformat(row.league_date))
    return max(found) if found else None


def _league_yesterday(moment: datetime) -> date:
    return ensure_utc(moment).astimezone(LEAGUE_ZONE).date() - timedelta(days=1)


def _dates_after(last: date, yesterday: date) -> list[date]:
    cursor = last + timedelta(days=1)
    days: list[date] = []
    while cursor <= yesterday:
        days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _header_int(headers, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None
