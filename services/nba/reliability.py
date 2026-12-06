"""Collection decisions, final-score reconciliation, and quality alerts.

Pregame rows are never updated. A repeated outcome with the same score is a
duplicate. The historical odds endpoint is not involved.
"""

from __future__ import annotations

import fcntl
import hashlib
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from domain.sports import EventStatus, SportsEvent, ensure_utc
from services.nba.elo import ELO_VERSION
from services.nba.checkpoints import MODE as CHECKPOINT_MODE
from services.nba.odds_budget import allows_request
from services.nba.prospective import (
    ProspectiveObservation,
    CollectionRun,
    window_name,
    _row,
)
from services.nba.results import CompletedGame

RETRY_LIMIT = 2
#: The tick sets this for the collector it starts, so that child does not take the lock its parent holds.
LOCK_HELD_ENV = "NBA_COLLECTOR_LOCK_HELD"
FATAL_STATUSES = {401, 403, 429}
UNRESOLVED_AFTER = timedelta(hours=4)
#: `skip_reason` on a run whose HTTP 200 body was not a list of events. Nothing was stored, so it is a failure.
PARTIAL_RESPONSE = "partial_response"


class CollectionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_odds: bool
    skip_reason: str | None
    game_ids: list[str]
    cluster_tip: datetime | None = None
    window_opens: datetime | None = None
    retries_remaining: int = 0


def exclusive_lock(path: Path):
    """Non-blocking exclusive lock. A second caller receives None and must not collect."""

    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def classify_provider(status: int | None) -> str:
    if status == 200:
        return "ok"
    if status in FATAL_STATUSES:
        return "fatal"
    return "retryable"


def consume_attempt(status: int | None, retries_remaining: int) -> tuple[str, int]:
    """One provider result. Fatal responses and a spent budget stop the loop."""

    kind = classify_provider(status)
    if kind == "ok":
        return "store", retries_remaining
    if kind == "fatal" or retries_remaining <= 0:
        return "stop", retries_remaining
    return "retry", retries_remaining - 1


def decide_collection(
    events: list[SportsEvent],
    now: datetime,
    observations: list[ProspectiveObservation],
    runs: list[CollectionRun],
    *,
    quota_remaining: int | None,
    credit_floor: int = 0,
    retry_limit: int = RETRY_LIMIT,
) -> CollectionDecision:
    """One current-slate request for the games inside the collection window.

    `credit_floor` credits are never spent: a request that would leave fewer is refused as `quota`. A transport
    error, a 5xx, or a 200 that is not a slate counts as a failure; more than `retry_limit` of them in the window
    stops the window.
    """

    moment = ensure_utc(now)
    scheduled = _scheduled(events, moment)
    inside = [event for event in scheduled if window_name(moment, event.start_time) == "inside"]
    if not inside:
        upcoming = next(iter(scheduled), None)
        if upcoming is None:
            reason = "no_eligible_games"
            opens = None
            tip = None
        else:
            tip = ensure_utc(upcoming.start_time)
            opens = tip - timedelta(minutes=20)
            reason = "before_window" if moment < opens else "window_passed"
        return CollectionDecision(
            request_odds=False,
            skip_reason=reason,
            game_ids=[],
            cluster_tip=tip,
            window_opens=opens,
        )
    ids = [str(event.provider_ids.get("nba")) for event in inside]
    if not allows_request(quota_remaining, credit_floor):
        return CollectionDecision(request_odds=False, skip_reason="quota", game_ids=ids, cluster_tip=ensure_utc(inside[0].start_time))
    window_runs = [run for run in runs if run.requests_made > 0 and _during(run.observed_at, inside)]
    if any(classify_provider(run.http_status) == "fatal" for run in window_runs):
        return CollectionDecision(request_odds=False, skip_reason="provider_rejected", game_ids=ids, cluster_tip=ensure_utc(inside[0].start_time))
    # A checkpoint is a separate, never-retried research request: its failures do not use up the window's retries.
    failures = [
        run
        for run in window_runs
        if run.mode != CHECKPOINT_MODE
        and (classify_provider(run.http_status) == "retryable" or run.skip_reason == PARTIAL_RESPONSE)
    ]
    if len(failures) > retry_limit:
        return CollectionDecision(request_odds=False, skip_reason="retry_limit", game_ids=ids, cluster_tip=ensure_utc(inside[0].start_time))
    captured = {
        row.official_game_id
        for row in observations
        if row.kind == "sportsbook" and row.window == "inside" and row.official_game_id in set(ids)
    }
    if captured == set(ids):
        return CollectionDecision(request_odds=False, skip_reason="already_collected", game_ids=ids, cluster_tip=ensure_utc(inside[0].start_time))
    return CollectionDecision(
        request_odds=True,
        skip_reason=None,
        game_ids=ids,
        cluster_tip=ensure_utc(inside[0].start_time),
        window_opens=ensure_utc(inside[0].start_time) - timedelta(minutes=20),
        retries_remaining=max(0, retry_limit - len(failures)),
    )


def reconcile(
    events: list[SportsEvent],
    observations: list[ProspectiveObservation],
    finals: list[CompletedGame],
    now: datetime,
) -> list[ProspectiveObservation]:
    """Append outcome rows. Pregame observations are not in the result and are not edited."""

    moment = ensure_utc(now)
    by_event = {str(event.provider_ids.get("nba")): event for event in events if event.provider_ids.get("nba")}
    by_final = {game.source_key: game for game in finals}
    ids = set(by_event) | set(by_final) | {row.official_game_id for row in observations}
    rows: list[ProspectiveObservation] = []
    for game_id in sorted(ids):
        event = by_event.get(game_id)
        final = by_final.get(game_id)
        if event is None and final is None:
            continue
        disposition = _disposition(event, final, moment)
        if disposition is None:
            continue
        status, home_score, away_score = disposition
        anchor = event or _event_from_final(final)
        if anchor is None:
            continue
        rows.append(
            _row(
                anchor,
                kind="outcome",
                market_type="result",
                status=status,
                window="after_window",
                comparable=False,
                observed_at=ensure_utc(anchor.start_time),
                model_version=ELO_VERSION,
                home_score=home_score,
                away_score=away_score,
                reconciled_at=moment,
                detail="final score is a new row",
                parts=("outcome", status, home_score, away_score),
            )
        )
    return rows


def awake_seconds(now: datetime, tipoff: datetime | None) -> int | None:
    """Seconds to hold an already-awake Mac. A sleeping Mac is not woken."""

    if tipoff is None:
        return None
    moment = ensure_utc(now)
    tip = ensure_utc(tipoff)
    opens = tip - timedelta(minutes=20)
    closes = tip - timedelta(minutes=10)
    if moment < opens - timedelta(minutes=30) or moment > closes:
        return None
    return max(60, int((closes - moment).total_seconds()) + 30)


def notify_window(now: datetime, tipoff: datetime | None, already_sent: bool) -> bool:
    """One notice in the half hour before a window opens. Sleep prevents the notice."""

    if already_sent or tipoff is None:
        return False
    moment = ensure_utc(now)
    opens = ensure_utc(tipoff) - timedelta(minutes=20)
    return opens - timedelta(minutes=30) <= moment < opens


def missed_window_records(
    events: list[SportsEvent],
    observations: list[ProspectiveObservation],
    runs: list[CollectionRun],
    now: datetime,
) -> list[ProspectiveObservation]:
    """Closed windows with no in-window sportsbook row. This does not invent prices."""

    moment = ensure_utc(now)
    inside = {
        row.official_game_id
        for row in observations
        if row.kind == "sportsbook" and row.window == "inside"
    }
    recorded = {row.official_game_id for row in observations if row.status == "missed_window"}
    templates = _templates(events, observations)
    rows: list[ProspectiveObservation] = []
    for game_id, template in sorted(templates.items()):
        tip = ensure_utc(template.tipoff)
        if game_id in inside or game_id in recorded:
            continue
        if moment <= tip - timedelta(minutes=10):
            continue
        reason = _absence_reason(tip, runs)
        rows.append(
            template.model_copy(
                update={
                    "observation_id": hashlib.sha256(f"{game_id}|missed_window|{reason}".encode()).hexdigest()[:32],
                    "kind": "coverage",
                    "market_type": "window",
                    "status": "missed_window",
                    "window": "after_window",
                    "comparable": False,
                    "observed_at": tip,
                    "detail": reason,
                    "home_probability": None,
                    "away_probability": None,
                    "home_american": None,
                    "away_american": None,
                    "home_no_vig": None,
                    "away_no_vig": None,
                    "yes_ask": None,
                    "last_trade_yes": None,
                    "last_trade_at": None,
                    "bookmaker": None,
                    "ticker": None,
                    "predicted_at": None,
                    "model_version": None,
                    "bookmaker_updated_at": None,
                    "provider_retrieved_at": None,
                    "best_home_american": None,
                    "best_away_american": None,
                    "home_score": None,
                    "away_score": None,
                    "reconciled_at": None,
                }
            )
        )
    return rows


def lifecycle_lines(observations: list[ProspectiveObservation]) -> list[str]:
    """One row per official game. The same observations produce the same lines."""

    grouped: dict[str, list[ProspectiveObservation]] = {}
    for row in observations:
        grouped.setdefault(row.official_game_id, []).append(row)
    lines = [
        "| Official game ID | Scheduled tipoff | Model prediction timestamp | Valid sportsbook observation status | Kalshi observation status | Collection-window status | Final outcome status | Reconciliation timestamp | Data-quality rejection reasons |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    quiet = {"valid", "outside_window", "final", "missed_window", "postponed", "canceled", "suspended", "unresolved"}
    for game_id, rows in sorted(grouped.items()):
        models = [row for row in rows if row.kind == "model" and row.predicted_at is not None]
        inside_models = [row for row in models if row.window == "inside"]
        model = inside_models[-1] if inside_models else (models[-1] if models else None)
        books = [row for row in rows if row.kind == "sportsbook"]
        kalshi = [row for row in rows if row.kind == "kalshi"]
        outcomes = [row for row in rows if row.kind == "outcome"]
        outcome = next((row for row in outcomes if row.status == "final"), None)
        if outcome is None and outcomes:
            outcome = outcomes[-1]
        missed = next((row for row in rows if row.status == "missed_window"), None)
        if any(row.kind == "sportsbook" and row.window == "inside" for row in rows):
            window = "collected"
        elif missed is not None:
            window = f"missed_window ({missed.detail})"
        else:
            window = "no in-window attempt"
        reasons = sorted({row.status for row in rows if row.status not in quiet})
        lines.append(
            "| {game} | {tip} | {predicted} | {books} | {kalshi} | {window} | {outcome} | {when} | {reasons} |".format(
                game=game_id,
                tip=ensure_utc(rows[0].tipoff).isoformat(),
                predicted="" if model is None or model.predicted_at is None else ensure_utc(model.predicted_at).isoformat(),
                books=_status_label(books),
                kalshi=_status_label(kalshi),
                window=window,
                outcome="" if outcome is None else outcome.status,
                when="" if outcome is None or outcome.reconciled_at is None else ensure_utc(outcome.reconciled_at).isoformat(),
                reasons=", ".join(reasons),
            )
        )
    return lines


def daily_coverage_lines(observations: list[ProspectiveObservation]) -> list[str]:
    """One row per tipoff date. Closed misses stay misses. No price is invented."""

    games: dict[str, dict[str, object]] = {}
    for row in observations:
        slot = games.setdefault(
            row.official_game_id,
            {"tip": ensure_utc(row.tipoff), "inside": False, "reason": None},
        )
        if row.kind == "sportsbook" and row.window == "inside":
            slot["inside"] = True
        if row.status == "missed_window":
            slot["reason"] = row.detail
    by_day: dict[str, list[tuple[str, dict[str, object]]]] = {}
    for game_id, slot in games.items():
        tip = slot["tip"]
        if not isinstance(tip, datetime):
            continue
        by_day.setdefault(tip.date().isoformat(), []).append((game_id, slot))
    lines = [
        "| Tipoff date (UTC) | Games | In-window sportsbook | Missed windows | Reasons |",
        "| --- | --- | --- | --- | --- |",
    ]
    for day, items in sorted(by_day.items()):
        missed = [item for item in items if item[1]["reason"] and not item[1]["inside"]]
        inside = [item for item in items if item[1]["inside"]]
        reasons = sorted({str(item[1]["reason"]) for item in missed})
        lines.append(f"| {day} | {len(items)} | {len(inside)} | {len(missed)} | {', '.join(reasons)} |")
    return lines


def idle_gaps(runs: list[CollectionRun], *, minimum: timedelta = timedelta(minutes=15)) -> list[str]:
    """Gaps longer than the 5-minute interval. launchd does not replay them."""

    times = sorted(ensure_utc(run.observed_at) for run in runs)
    found: list[str] = []
    for left, right in zip(times, times[1:]):
        if right - left < minimum:
            continue
        minutes = int((right - left).total_seconds() // 60)
        found.append(f"- {left.isoformat()} to {right.isoformat()} ({minutes} minutes)")
    return found


def first_comparison_problems(observations: list[ProspectiveObservation]) -> list[str]:
    """Portland–Utah in-window comparison. Empty means the stored rows still match."""

    game_id = "0022600340"
    rows = [row for row in observations if row.official_game_id == game_id]
    if not rows:
        return ["portland comparison is not in this log"]
    problems: list[str] = []
    models = [row for row in rows if row.kind == "model" and row.window == "inside" and row.model_version == ELO_VERSION]
    if len(models) != 1 or models[0].home_probability != Decimal("0.88358307"):
        problems.append("inside elo probability is not 0.88358307")
    consensus = [row for row in rows if row.kind == "consensus" and row.window == "inside" and row.status == "valid"]
    if len(consensus) != 1 or consensus[0].home_no_vig != Decimal("0.77617368"):
        problems.append("inside consensus is not 0.77617368")
    elif consensus[0].home_no_vig is None or consensus[0].away_no_vig is None:
        problems.append("consensus probabilities are incomplete")
    elif consensus[0].home_no_vig + consensus[0].away_no_vig != 1:
        problems.append("consensus probabilities do not sum to 1")
    books = [row for row in rows if row.kind == "sportsbook" and row.window == "inside"]
    if len(books) != 9:
        problems.append("inside sportsbook count is not 9")
    cutoff = models[0].predicted_at if len(models) == 1 else None
    for book in books:
        if book.status != "valid" or book.home_american is None or book.away_american is None:
            problems.append(f"{book.bookmaker or 'book'} is not a complete moneyline")
        elif book.bookmaker_updated_at is None or cutoff is None or ensure_utc(book.bookmaker_updated_at) > ensure_utc(cutoff):
            problems.append(f"{book.bookmaker or 'book'} timestamp is not before the prediction")
    portland = [
        row for row in rows
        if row.kind == "kalshi" and row.window == "inside" and (row.ticker or "").endswith("-POR")
    ]
    if len(portland) != 1 or portland[0].yes_ask != Decimal("0.7900") or portland[0].last_trade_yes is None:
        problems.append("kalshi portland ask is not 0.7900 with a separate last trade")
    separated = [
        row for row in rows
        if row.kind == "kalshi" and row.yes_ask is not None and row.last_trade_yes is not None and row.yes_ask != row.last_trade_yes
    ]
    if not separated:
        problems.append("no kalshi row keeps last trade separate from the ask")
    if any(row.home_id != "por" or row.away_id != "uta" for row in rows if row.kind != "coverage"):
        problems.append("official home and away identity changed")
    return problems


def alerts(
    events: list[SportsEvent],
    observations: list[ProspectiveObservation],
    runs: list[CollectionRun],
    now: datetime,
) -> list[str]:
    moment = ensure_utc(now)
    found: list[str] = []
    inside_books = {
        row.official_game_id
        for row in observations
        if row.kind == "sportsbook" and row.window == "inside"
    }
    outcomes: dict[str, str] = {}
    for row in observations:
        if row.kind != "outcome" or outcomes.get(row.official_game_id) == "final":
            continue
        outcomes[row.official_game_id] = row.status
    for event in events:
        game_id = str(event.provider_ids.get("nba") or "")
        if not game_id or event.status is not EventStatus.SCHEDULED:
            continue
        if window_name(moment, event.start_time) == "after_window" and game_id not in inside_books:
            found.append(f"missed_window {game_id}")
        if ensure_utc(event.start_time) + UNRESOLVED_AFTER < moment and outcomes.get(game_id) != "final":
            found.append(f"missing_final {game_id}")
    for run in runs:
        if run.requests_made and classify_provider(run.http_status) != "ok":
            found.append(f"odds_request_failed {run.observed_at.isoformat()} {run.http_status}")
    for row in observations:
        if row.status in {
            "odds_unmatched",
            "ambiguous_market",
            "home_away_swapped",
            "stale_for_window",
            "invalid_odds",
            "incomplete_market",
            "quote_after_cutoff",
            "kalshi_request_failed",
            "kalshi_unmatched",
            "incomplete_order_book",
            "model_missing",
        }:
            found.append(f"{row.status} {row.official_game_id}")
    return found


def _scheduled(events: list[SportsEvent], now: datetime) -> list[SportsEvent]:
    return sorted(
        (
            event
            for event in events
            if event.status is EventStatus.SCHEDULED
            and event.provider_ids.get("nba")
            and ensure_utc(event.start_time) > now
        ),
        key=lambda event: event.start_time,
    )


def _during(observed_at: datetime, inside: list[SportsEvent]) -> bool:
    opens = [ensure_utc(event.start_time) - timedelta(minutes=20) for event in inside]
    closes = [ensure_utc(event.start_time) - timedelta(minutes=10) for event in inside]
    if not opens:
        return False
    return min(opens) <= ensure_utc(observed_at) <= max(closes)


def _disposition(
    event: SportsEvent | None,
    final: CompletedGame | None,
    now: datetime,
) -> tuple[str, int | None, int | None] | None:
    if event is not None and event.status in {EventStatus.POSTPONED, EventStatus.CANCELED, EventStatus.SUSPENDED}:
        if final is not None:
            return ("conflicting_result", None, None)
        return (event.status.value, None, None)
    if final is not None:
        return ("final", final.home_score, final.away_score)
    if event is not None and event.status in {EventStatus.IN_PROGRESS, EventStatus.FINAL}:
        return None
    if event is not None and ensure_utc(event.start_time) + UNRESOLVED_AFTER < now:
        return ("unresolved", None, None)
    return None


def _event_from_final(game: CompletedGame | None) -> SportsEvent | None:
    if game is None:
        return None
    from domain.sports import Competitor, Sport

    return SportsEvent(
        id=f"evt_nba_{game.source_key}",
        sport=Sport.NBA,
        league="nba",
        home=Competitor(id=game.home_id, name=game.home_name),
        away=Competitor(id=game.away_id, name=game.away_name),
        start_time=game.start_time,
        status=EventStatus.FINAL,
        provider_ids={"nba": game.source_key},
        canonical_key=game.canonical_key,
        game_date=game.league_date,
    )


def _status_label(rows: list[ProspectiveObservation]) -> str:
    if any(row.status == "valid" for row in rows):
        return "valid"
    statuses = sorted({row.status for row in rows})
    return ", ".join(statuses) if statuses else "none"


def _templates(
    events: list[SportsEvent],
    observations: list[ProspectiveObservation],
) -> dict[str, ProspectiveObservation]:
    found: dict[str, ProspectiveObservation] = {}
    for row in observations:
        if row.kind in {"coverage", "outcome"}:
            continue
        found.setdefault(row.official_game_id, row)
    for event in events:
        game_id = str(event.provider_ids.get("nba") or "")
        if not game_id or game_id in found:
            continue
        if event.status in {EventStatus.POSTPONED, EventStatus.CANCELED, EventStatus.SUSPENDED}:
            continue
        found[game_id] = _row(
            event,
            kind="coverage",
            market_type="window",
            status="pending",
            window="after_window",
            comparable=False,
            observed_at=ensure_utc(event.start_time),
            detail="",
            parts=("template",),
        )
    return found


def upcoming_lines(events: list[SportsEvent], now: datetime) -> list[str]:
    moment = ensure_utc(now)
    lines = [
        "| Official game ID | Tipoff | Window opens | Window closes |",
        "| --- | --- | --- | --- |",
    ]
    coming = [
        event
        for event in events
        if event.status is EventStatus.SCHEDULED
        and event.provider_ids.get("nba")
        and ensure_utc(event.start_time) > moment
    ]
    for event in sorted(coming, key=lambda item: item.start_time):
        tip = ensure_utc(event.start_time)
        lines.append(
            f"| {event.provider_ids.get('nba')} | {tip.isoformat()} | {(tip - timedelta(minutes=20)).isoformat()} | {(tip - timedelta(minutes=10)).isoformat()} |"
        )
    if len(lines) == 2:
        lines.append("| none | | | |")
    return lines


def lifecycle_document(
    observations: list[ProspectiveObservation],
    runs: list[CollectionRun],
    events: list[SportsEvent],
    now: datetime,
) -> str:
    """Coverage, lifecycle, and the sleep limitation. The same inputs produce the same text."""

    problems = first_comparison_problems(observations)
    if problems == ["portland comparison is not in this log"]:
        comparison = "The Portland–Utah in-window rows are not in this log."
    elif problems:
        comparison = "\n".join(f"- {item}" for item in problems)
    else:
        comparison = (
            "The stored Portland–Utah comparison still matches the in-window rows: "
            "Elo home probability 0.88358307 (0.884), consensus 0.77617368 (0.776), "
            "nine valid moneylines with bookmaker timestamps before the prediction, "
            "Kalshi Portland ask 0.7900, and a separate last trade on the earlier Utah row. "
            "Official game ID 0022600340. Home Portland, away Utah."
        )
        final = next(
            (
                row
                for row in observations
                if row.official_game_id == "0022600340" and row.kind == "outcome" and row.status == "final"
            ),
            None,
        )
        if final is not None and final.reconciled_at is not None:
            comparison += (
                f" The appended outcome is home {final.home_score}, away {final.away_score}, "
                f"reconciled at {ensure_utc(final.reconciled_at).isoformat()}. The priced rows were not edited."
            )
    gaps = idle_gaps(runs)
    gap_text = "\n".join(gaps) if gaps else "- No gap longer than 15 minutes is in this run log."
    sections = [
        "# NBA game lifecycle",
        "",
        "Champion remains `nba-elo-v1`. This report does not change a model prediction or a market observation. "
        "Missed pregame prices are not backfilled. The historical odds endpoint is not called.",
        "",
        "A local scheduler cannot guarantee collection while the Mac is unavailable. "
        "One tip cluster, Utah at Portland, has been collected inside its window. "
        "Two clusters on the same night were missed. Automatic collection is not yet reliable across tip clusters.",
        "",
        "## Availability",
        "",
        "Read on 2026-12-04 and left unchanged:",
        "",
        "- `pmset` sleep is 1 minute on battery and on AC power. Display sleep is 2 minutes on battery and 5 minutes on AC.",
        "- Wake on LAN (`womp`) is off on battery and on while connected to power. `networkoversleep` is off.",
        "- The launch agent `com.researchagent.nba-collection` uses `StartInterval` 300 and `RunAtLoad` false. It does not use `KeepAlive`.",
        "- launchd does not replay a `StartInterval` fire that occurs while the Mac is asleep. After wake, the next tick runs one fresh decision. If the window has closed, the reason is `window_passed` and the Odds API is not called.",
        "- A window with no run during tip-minus-20 through tip-minus-10 is `machine_unavailable`. A run in that interval whose odds request was not HTTP 200 is `provider_failure`.",
        "",
        "### Tick gaps",
        "",
        gap_text,
        "",
        "## What stays awake",
        "",
        "When a tick is already running and the next tip falls between 30 minutes before its window and the window close, the collector starts `caffeinate -i` until that window closes. "
        "That is a process assertion. It does not change system sleep settings, and it does not wake a Mac that is already asleep. "
        "One local notification is posted in that half hour, only if a tick runs. "
        "If the Mac is asleep before then, the window is missed and recorded after wake. No late odds request is made.",
        "",
        "## Upcoming tip clusters",
        "",
        *upcoming_lines(events, now),
        "",
        "## Daily collection coverage",
        "",
        *daily_coverage_lines(observations),
        "",
        "## Collected games",
        "",
        *lifecycle_lines(observations),
        "",
        "## Portland–Utah",
        "",
        comparison,
        "",
        "Outcome rows are appended separately. The original observation lines stay in place.",
        "",
    ]
    return "\n".join(sections)


def _absence_reason(tipoff: datetime, runs: list[CollectionRun]) -> str:
    start = ensure_utc(tipoff) - timedelta(minutes=20)
    end = ensure_utc(tipoff) - timedelta(minutes=10)
    during = [run for run in runs if start <= ensure_utc(run.observed_at) <= end]
    if not during:
        return "machine_unavailable"
    if any(run.requests_made and classify_provider(run.http_status) != "ok" for run in during):
        return "provider_failure"
    for run in during:
        if run.skip_reason in {"quota", "provider_rejected", "retry_limit", "schedule_unavailable", "partial_response"}:
            return run.skip_reason
    return "not_collected"
