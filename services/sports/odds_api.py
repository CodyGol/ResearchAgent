"""Read-only dry run against the-odds-api.com for NFL Week 7.

This module does not write snapshots, does not call Tavily, and does not change
the odds math. A missing key returns before any network call. The market
`last_update` is the quote time. Kickoff and retrieval time are not substitutes.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Callable, Mapping
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ConfigDict, Field

from domain.sports import (
    MarketType,
    OddsFormat,
    OddsQuote,
    RawOddsQuote,
    SelectionSide,
    Sport,
    SportsEvent,
    ensure_utc,
)
from services.sports.odds import line_magnitude_key, normalize_raw_quote
from services.sports.quality import (
    DEFAULT_CLOCK_SKEW_TOLERANCE,
    MarketQuoteStatus,
    MarketWarning,
    assess_quotes,
)
from services.sports.slate import build_slate_projection

ODDS_API_ORIGIN = "https://api.the-odds-api.com"
SPORT_KEY = "americanfootball_nfl"
NBA_SPORT_KEY = "basketball_nba"
NBA_MARKETS = "h2h"
REGION = "us"
MARKETS = "h2h,spreads,totals"
PROVIDER_NAME = "the_odds_api"
REQUEST_TIMEOUT_SECONDS = 10.0
KICKOFF_TOLERANCE = timedelta(minutes=2)
_MARKET_TYPES = {
    "h2h": MarketType.MONEYLINE,
    "spreads": MarketType.SPREAD,
    "totals": MarketType.TOTAL,
}

Fetch = Callable[[str, float], object]


class DryRunStatus(str, Enum):
    NOT_CONFIGURED = "not_configured"
    AUTH_FAILED = "auth_failed"
    QUOTA = "quota"
    TIMEOUT = "timeout"
    TRANSPORT_ERROR = "transport_error"
    HTTP_ERROR = "http_error"
    MALFORMED = "malformed"
    COMPLETED = "completed"


class UnmatchedProviderEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_event_id: str | None
    away_team: str
    home_team: str
    commence_time: str | None
    reason: str


class DryRunSelectionView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    side: str
    source_price: str
    fair_probability: str


class DryRunMarketView(BaseModel):
    """In-memory no-vig result. Not a forecast and not a stored quote."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    market_type: str
    bookmaker: str
    line_key: str | None
    calculation: str = "dry_run_market_implied"
    selections: list[DryRunSelectionView]


class DryRunReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: DryRunStatus
    message: str
    scheduled_events: int
    provider_events: int = 0
    matched_events: int = 0
    unmatched_provider_events: list[UnmatchedProviderEvent] = Field(default_factory=list)
    ambiguous_event_ids: list[str] = Field(default_factory=list)
    market_counts: dict[str, int] = Field(default_factory=dict)
    bookmaker_count: int = 0
    missing_timestamp_count: int = 0
    invalid_timestamp_count: int = 0
    candidate_quotes_parsed: int = 0
    candidates_with_bookmaker_timestamp: int = 0
    fresh_candidates: int = 0
    complete_markets: int = 0
    eligible_for_novig: int = 0
    rejection_counts: dict[str, int] = Field(default_factory=dict)
    quota_remaining: int | None = None
    quota_used: int | None = None
    quota_last: int | None = None
    requests_made: int = 0
    wrote_snapshots: bool = False
    eligible_markets: list[DryRunMarketView] = Field(default_factory=list)


@dataclass(frozen=True)
class Week7Prepared:
    """One provider response and the Week 7 observations that passed validation."""

    report: DryRunReport
    events: list[SportsEvent]
    quotes: list[OddsQuote]


def _pack(
    report: DryRunReport,
    events: list[SportsEvent] | None = None,
    quotes: list[OddsQuote] | None = None,
) -> Week7Prepared:
    return Week7Prepared(report=report, events=list(events or []), quotes=list(quotes or []))


def odds_api_request_url(api_key: str) -> str:
    """One current-odds request. Three markets and one region."""

    query = urlencode(
        {
            "regions": REGION,
            "markets": MARKETS,
            "oddsFormat": "american",
            "apiKey": api_key,
        }
    )
    return f"{ODDS_API_ORIGIN}/v4/sports/{SPORT_KEY}/odds?{query}"


def dry_run_nfl_week7(
    *,
    api_key: str | None,
    events: list[SportsEvent] | None = None,
    now: datetime | None = None,
    max_age: timedelta | None = None,
    fetch: Fetch | None = None,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
) -> DryRunReport:
    """Validate one provider response in memory. Never writes the quote store."""

    return prepare_nfl_week7(
        api_key=api_key,
        events=events,
        now=now,
        max_age=max_age,
        fetch=fetch,
        timeout_seconds=timeout_seconds,
    ).report


def prepare_nfl_week7(
    *,
    api_key: str | None,
    events: list[SportsEvent] | None = None,
    now: datetime | None = None,
    max_age: timedelta | None = None,
    fetch: Fetch | None = None,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
) -> Week7Prepared:
    """Fetch one odds response and return the observations that passed validation."""

    schedule = events if events is not None else _load_schedule()
    assessed_at = ensure_utc(now or datetime.now(timezone.utc))
    window = max_age if max_age is not None else _default_max_age()
    key = (api_key or "").strip()
    if not key:
        return _pack(
            DryRunReport(
                status=DryRunStatus.NOT_CONFIGURED,
                message=(
                    "Set THE_ODDS_API_KEY to send one request to "
                    f"{ODDS_API_ORIGIN}/v4/sports/{SPORT_KEY}/odds. No request was sent."
                ),
                scheduled_events=len(schedule),
            )
        )
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    caller = fetch or _httpx_fetch
    try:
        response = caller(odds_api_request_url(key), timeout_seconds)
    except httpx.TimeoutException:
        return _pack(_failed(DryRunStatus.TIMEOUT, "The Odds API request timed out.", len(schedule), requests_made=1))
    except Exception as exc:
        return _pack(
            _failed(
                DryRunStatus.TRANSPORT_ERROR,
                f"The Odds API request failed ({type(exc).__name__}).",
                len(schedule),
                requests_made=1,
            )
        )
    status_code = getattr(response, "status_code", None)
    headers = getattr(response, "headers", {}) or {}
    quota = _quota(headers)
    if status_code in (401, 403):
        return _pack(
            _failed(
                DryRunStatus.AUTH_FAILED,
                f"The Odds API rejected the key (HTTP {status_code}).",
                len(schedule),
                requests_made=1,
                quota=quota,
            )
        )
    if status_code == 429:
        return _pack(
            _failed(
                DryRunStatus.QUOTA,
                "The Odds API returned HTTP 429. The dry run does not retry.",
                len(schedule),
                requests_made=1,
                quota=quota,
            )
        )
    if status_code != 200:
        return _pack(
            _failed(
                DryRunStatus.HTTP_ERROR,
                f"The Odds API returned HTTP {status_code}.",
                len(schedule),
                requests_made=1,
                quota=quota,
            )
        )
    try:
        payload = response.json()
    except Exception:
        return _pack(
            _failed(
                DryRunStatus.MALFORMED,
                "The Odds API response was not JSON.",
                len(schedule),
                requests_made=1,
                quota=quota,
            )
        )
    if not isinstance(payload, list):
        return _pack(
            _failed(
                DryRunStatus.MALFORMED,
                "The Odds API odds response was not a list.",
                len(schedule),
                requests_made=1,
                quota=quota,
            )
        )
    report, matched_events, eligible_quotes = _assess_payload(payload, schedule, assessed_at, window)
    report.requests_made = 1
    report.quota_remaining = quota[0]
    report.quota_used = quota[1]
    report.quota_last = quota[2]
    return _pack(report, matched_events, eligible_quotes)


def _httpx_fetch(url: str, timeout: float) -> httpx.Response:
    with httpx.Client(timeout=timeout) as client:
        return client.get(url)


def _load_schedule() -> list[SportsEvent]:
    from services.sports.provider import production_fixture_provider

    return production_fixture_provider().fetch_upcoming().events


def _default_max_age() -> timedelta:
    from config import settings

    return timedelta(seconds=settings.sports_quote_max_age_seconds)


def _failed(
    status: DryRunStatus,
    message: str,
    scheduled: int,
    *,
    requests_made: int,
    quota: tuple[int | None, int | None, int | None] = (None, None, None),
) -> DryRunReport:
    return DryRunReport(
        status=status,
        message=message,
        scheduled_events=scheduled,
        requests_made=requests_made,
        quota_remaining=quota[0],
        quota_used=quota[1],
        quota_last=quota[2],
    )


def _quota(headers: Mapping[str, str]) -> tuple[int | None, int | None, int | None]:
    folded = {str(key).lower(): value for key, value in headers.items()}
    return (
        _optional_int(folded.get("x-requests-remaining")),
        _optional_int(folded.get("x-requests-used")),
        _optional_int(folded.get("x-requests-last")),
    )


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


def _assess_payload(
    payload: list[object],
    schedule: list[SportsEvent],
    now: datetime,
    max_age: timedelta,
) -> tuple[DryRunReport, list[SportsEvent], list[OddsQuote]]:
    by_pair: dict[tuple[str, str], list[SportsEvent]] = defaultdict(list)
    for event in schedule:
        by_pair[(_team(event.away.name), _team(event.home.name))].append(event)
    reasons: dict[str, int] = defaultdict(int)
    unmatched: list[UnmatchedProviderEvent] = []
    assignments: dict[str, tuple[SportsEvent, object]] = {}
    ambiguous: set[str] = set()
    provider_events = 0
    for item in payload:
        if not isinstance(item, dict):
            reasons["invalid_event"] += 1
            continue
        provider_events += 1
        matched = _match_event(item, by_pair, unmatched, reasons)
        if matched is None:
            continue
        provider_id = item.get("id") if isinstance(item.get("id"), str) else None
        if matched.id in assignments:
            ambiguous.add(matched.id)
            continue
        assignments[matched.id] = (matched, item)
    for event_id in ambiguous:
        assignments.pop(event_id, None)
        reasons["ambiguous_event"] += 1
    raw_quotes: list[RawOddsQuote] = []
    missing_timestamps = 0
    invalid_timestamps = 0
    for event, item in assignments.values():
        parsed, missing, invalid = _event_quotes(event, item, reasons)
        raw_quotes.extend(parsed)
        missing_timestamps += missing
        invalid_timestamps += invalid
    normalized = [normalize_raw_quote(quote) for quote in raw_quotes]
    assessments = assess_quotes(normalized, now=now, max_age=max_age) if normalized else []
    fresh = sum(1 for quote in normalized if _is_fresh(quote.captured_at, now, max_age))
    complete = [
        item
        for item in assessments
        if MarketWarning.INCOMPLETE not in item.warnings
        and MarketWarning.INVALID_LINE not in item.warnings
        and MarketWarning.CONFLICTING_PRICES not in item.warnings
    ]
    eligible = [item for item in complete if item.status is MarketQuoteStatus.OK and item.margin_method == "proportional"]
    projection = build_slate_projection(schedule, raw_quotes, generated_at=now, max_age=max_age)
    eligible_ids = {(item.event_id, item.market_type, item.bookmaker, item.line_key) for item in eligible}
    views: list[DryRunMarketView] = []
    for row in projection.rows:
        for market in row.markets:
            identity = (row.event_id, market.market_type, market.bookmaker, market.line_key)
            if identity not in eligible_ids:
                continue
            if any(selection.fair_probability is None for selection in market.selections):
                continue
            views.append(
                DryRunMarketView(
                    event_id=row.event_id,
                    market_type=market.market_type.value,
                    bookmaker=market.bookmaker,
                    line_key=market.line_key,
                    selections=[
                        DryRunSelectionView(
                            side=selection.side.value,
                            source_price=selection.source_price,
                            fair_probability=format(selection.fair_probability, "f"),
                        )
                        for selection in market.selections
                    ],
                )
            )
    counts: dict[str, int] = defaultdict(int)
    for quote in normalized:
        counts[quote.market_type.value] += 1
    view_ids = {(view.event_id, view.market_type, view.bookmaker, view.line_key) for view in views}
    eligible_quotes = [
        quote
        for quote in normalized
        if (
            quote.event_id,
            quote.market_type.value,
            quote.bookmaker,
            None if quote.line is None else line_magnitude_key(quote.line),
        )
        in view_ids
    ]
    report = DryRunReport(
        status=DryRunStatus.COMPLETED,
        message="Dry run finished in memory. No quote snapshot was written.",
        scheduled_events=len(schedule),
        provider_events=provider_events,
        matched_events=len(assignments),
        unmatched_provider_events=unmatched,
        ambiguous_event_ids=sorted(ambiguous),
        market_counts=dict(sorted(counts.items())),
        bookmaker_count=len({quote.bookmaker for quote in normalized}),
        missing_timestamp_count=missing_timestamps,
        invalid_timestamp_count=invalid_timestamps,
        candidate_quotes_parsed=len(normalized),
        candidates_with_bookmaker_timestamp=len(normalized),
        fresh_candidates=fresh,
        complete_markets=len(complete),
        eligible_for_novig=len(views),
        rejection_counts=dict(sorted(reasons.items())),
        eligible_markets=views,
    )
    matched_events = [event for event, _item in assignments.values()]
    return report, matched_events, eligible_quotes


def _match_event(
    item: dict[str, object],
    by_pair: dict[tuple[str, str], list[SportsEvent]],
    unmatched: list[UnmatchedProviderEvent],
    reasons: dict[str, int],
) -> SportsEvent | None:
    provider_id = item.get("id") if isinstance(item.get("id"), str) else None
    home = item.get("home_team") if isinstance(item.get("home_team"), str) else ""
    away = item.get("away_team") if isinstance(item.get("away_team"), str) else ""
    commence_raw = item.get("commence_time") if isinstance(item.get("commence_time"), str) else None
    sport = item.get("sport_key")
    if sport not in (None, SPORT_KEY):
        reasons["wrong_sport"] += 1
        unmatched.append(_unmatched(provider_id, away, home, commence_raw, "wrong_sport"))
        return None
    pair = (_team(away), _team(home))
    swapped = (_team(home), _team(away))
    if pair not in by_pair and swapped in by_pair:
        reasons["home_away_swapped"] += 1
        unmatched.append(_unmatched(provider_id, away, home, commence_raw, "home_away_swapped"))
        return None
    candidates = by_pair.get(pair, [])
    if not candidates:
        reasons["outside_week7"] += 1
        unmatched.append(_unmatched(provider_id, away, home, commence_raw, "outside_week7"))
        return None
    if commence_raw is None:
        reasons["missing_commence_time"] += 1
        unmatched.append(_unmatched(provider_id, away, home, None, "missing_commence_time"))
        return None
    try:
        commence = _parse_time(commence_raw)
    except ValueError:
        reasons["invalid_commence_time"] += 1
        unmatched.append(_unmatched(provider_id, away, home, commence_raw, "invalid_commence_time"))
        return None
    timed = [event for event in candidates if abs(event.start_time - commence) <= KICKOFF_TOLERANCE]
    if len(timed) != 1:
        reason = "ambiguous_schedule_match" if len(timed) > 1 else "kickoff_mismatch"
        reasons[reason] += 1
        unmatched.append(_unmatched(provider_id, away, home, commence_raw, reason))
        return None
    return timed[0]


def _event_quotes(
    event: SportsEvent,
    item: dict[str, object],
    reasons: dict[str, int],
) -> tuple[list[RawOddsQuote], int, int]:
    provider_event_id = item.get("id") if isinstance(item.get("id"), str) else None
    if provider_event_id is not None and not _safe_token(provider_event_id):
        provider_event_id = None
    books = item.get("bookmakers")
    if not isinstance(books, list):
        return [], 0, 0
    quotes: list[RawOddsQuote] = []
    missing = 0
    invalid = 0
    home = item.get("home_team") if isinstance(item.get("home_team"), str) else event.home.name
    away = item.get("away_team") if isinstance(item.get("away_team"), str) else event.away.name
    for book in books:
        if not isinstance(book, dict):
            reasons["invalid_bookmaker"] += 1
            continue
        book_key = book.get("key")
        if not isinstance(book_key, str) or not _safe_slug(book_key):
            reasons["invalid_bookmaker"] += 1
            continue
        markets = book.get("markets")
        if not isinstance(markets, list):
            continue
        for market in markets:
            if not isinstance(market, dict):
                reasons["invalid_market"] += 1
                continue
            market_key = market.get("key")
            if market_key not in _MARKET_TYPES:
                reasons["unexpected_market"] += 1
                continue
            outcomes = market.get("outcomes")
            if not isinstance(outcomes, list):
                reasons["invalid_market"] += 1
                continue
            if market_key == "h2h" and any(
                isinstance(outcome, dict) and _team(str(outcome.get("name", ""))) == "draw"
                for outcome in outcomes
            ):
                reasons["three_way_moneyline"] += 1
                continue
            captured, timestamp_problem = _market_timestamp(market.get("last_update"))
            if timestamp_problem == "missing":
                missing += len(outcomes)
                reasons["missing_bookmaker_timestamp"] += len(outcomes)
                continue
            if timestamp_problem == "invalid" or captured is None:
                invalid += len(outcomes)
                reasons["invalid_bookmaker_timestamp"] += len(outcomes)
                continue
            quotes.extend(
                _outcomes_to_quotes(
                    event,
                    provider_event_id,
                    book_key,
                    market_key,
                    outcomes,
                    captured,
                    home,
                    away,
                    reasons,
                )
            )
    return quotes, missing, invalid


def _outcomes_to_quotes(
    event: SportsEvent,
    provider_event_id: str | None,
    book_key: str,
    market_key: str,
    outcomes: list[object],
    captured: datetime,
    home: str,
    away: str,
    reasons: dict[str, int],
) -> list[RawOddsQuote]:
    parsed: list[tuple[SelectionSide, str, Decimal | None]] = []
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            reasons["invalid_outcome"] += 1
            continue
        name = outcome.get("name")
        if not isinstance(name, str):
            reasons["unrecognized_selection"] += 1
            continue
        side = _selection(market_key, name, home, away)
        if side is None:
            reasons["unrecognized_selection"] += 1
            continue
        try:
            price = _american_price(outcome.get("price"))
        except ValueError:
            reasons["invalid_price"] += 1
            continue
        try:
            line = _line(market_key, outcome.get("point"))
        except ValueError:
            reasons["invalid_line"] += 1
            continue
        parsed.append((side, price, line))
    if market_key in {"spreads", "totals"} and not _lines_match(market_key, parsed):
        reasons["unmirrored_line"] += len(parsed)
        return []
    kept: dict[SelectionSide, tuple[str, Decimal | None]] = {}
    for side, price, line in parsed:
        previous = kept.get(side)
        if previous is None:
            kept[side] = (price, line)
            continue
        if previous == (price, line):
            reasons["duplicate_candidate"] += 1
            continue
        reasons["conflicting_candidate"] += 1
        kept.pop(side, None)
    quotes: list[RawOddsQuote] = []
    for side, (price, line) in kept.items():
        identity = "|".join(
            (
                PROVIDER_NAME,
                book_key,
                event.id,
                market_key,
                side.value,
                "" if line is None else format(line, "f"),
                captured.isoformat(),
            )
        )
        quote_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
        quotes.append(
            RawOddsQuote(
                id=quote_id,
                event_id=event.id,
                market_type=_MARKET_TYPES[market_key],
                side=side,
                line=None if line is None else format(line, "f"),
                bookmaker=book_key.lower(),
                provider=PROVIDER_NAME,
                captured_at=captured,
                source_format=OddsFormat.AMERICAN,
                source_price=price,
                provider_event_id=provider_event_id,
            )
        )
    return quotes


def _lines_match(market_key: str, parsed: list[tuple[SelectionSide, str, Decimal | None]]) -> bool:
    by_side = {side: line for side, _price, line in parsed}
    if market_key == "spreads":
        home = by_side.get(SelectionSide.HOME)
        away = by_side.get(SelectionSide.AWAY)
        if home is None or away is None:
            return True
        return home == -away
    over = by_side.get(SelectionSide.OVER)
    under = by_side.get(SelectionSide.UNDER)
    if over is None or under is None:
        return True
    return over == under


def _market_timestamp(value: object) -> tuple[datetime | None, str | None]:
    if value is None:
        return None, "missing"
    try:
        return _parse_time(value), None
    except ValueError:
        return None, "invalid"


def _selection(market_key: str, name: str, home: str, away: str) -> SelectionSide | None:
    if market_key == "totals":
        folded = name.strip().casefold()
        if folded == "over":
            return SelectionSide.OVER
        if folded == "under":
            return SelectionSide.UNDER
        return None
    if _team(name) == _team(home):
        return SelectionSide.HOME
    if _team(name) == _team(away):
        return SelectionSide.AWAY
    return None


def _american_price(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or value == 0:
        raise ValueError("invalid_price")
    if value > 0:
        return f"+{value}"
    return str(value)


def _line(market_key: str, value: object) -> Decimal | None:
    if market_key == "h2h":
        if value is not None:
            raise ValueError("invalid_line")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("invalid_line")
    line = Decimal(str(value))
    if market_key == "totals" and line <= 0:
        raise ValueError("invalid_line")
    return line


def _parse_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("invalid_timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return ensure_utc(parsed)


def _is_fresh(captured: datetime, now: datetime, max_age: timedelta) -> bool:
    if captured - now > DEFAULT_CLOCK_SKEW_TOLERANCE:
        return False
    return now - captured <= max_age


def _team(name: str) -> str:
    return " ".join(name.casefold().split())


def _safe_slug(value: str) -> bool:
    import re

    return re.fullmatch(r"[a-z][a-z0-9_]{1,63}", value.strip().lower()) is not None


def _safe_token(value: str) -> bool:
    import re

    return re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", value) is not None


class NbaOddsRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    provider_event_id: str | None = None
    detail: str = ""


class NbaOddsPreparation(BaseModel):
    """Moneyline observations that can be appended. Stale and one-sided books are absent."""

    model_config = ConfigDict(extra="forbid")

    requests_made: int = 0
    quotes: list[OddsQuote] = Field(default_factory=list)
    matched_event_ids: list[str] = Field(default_factory=list)
    rejections: list[NbaOddsRejection] = Field(default_factory=list)
    message: str = ""


def odds_api_nba_moneyline_url(api_key: str) -> str:
    """One NBA moneyline request. Spreads and totals are not requested."""

    query = urlencode(
        {
            "regions": REGION,
            "markets": NBA_MARKETS,
            "oddsFormat": "american",
            "apiKey": api_key,
        }
    )
    return f"{ODDS_API_ORIGIN}/v4/sports/{NBA_SPORT_KEY}/odds?{query}"


def prepare_nba_moneylines(
    *,
    api_key: str | None,
    events: list[SportsEvent],
    payload: list[object] | None = None,
    now: datetime | None = None,
    max_age: timedelta | None = None,
    fetch: Fetch | None = None,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
) -> NbaOddsPreparation:
    """Validate NBA moneylines against the canonical schedule. A missing key makes no request."""

    assessed_at = ensure_utc(now or datetime.now(timezone.utc))
    window = max_age if max_age is not None else _default_max_age()
    if payload is not None:
        return assess_nba_moneylines(payload, events, now=assessed_at, max_age=window)
    key = (api_key or "").strip()
    if not key:
        return NbaOddsPreparation(
            message=(
                "Set THE_ODDS_API_KEY to send one request to "
                f"{ODDS_API_ORIGIN}/v4/sports/{NBA_SPORT_KEY}/odds. No request was sent."
            )
        )
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    caller = fetch or _httpx_fetch
    try:
        response = caller(odds_api_nba_moneyline_url(key), timeout_seconds)
    except Exception as exc:
        return NbaOddsPreparation(requests_made=1, message=f"The Odds API request failed ({type(exc).__name__}).")
    if getattr(response, "status_code", None) != 200:
        return NbaOddsPreparation(
            requests_made=1,
            message=f"The Odds API returned HTTP {getattr(response, 'status_code', None)}.",
        )
    try:
        body = response.json()
    except Exception:
        return NbaOddsPreparation(requests_made=1, message="The Odds API response was not JSON.")
    if not isinstance(body, list):
        return NbaOddsPreparation(requests_made=1, message="The Odds API odds response was not a list.")
    prepared = assess_nba_moneylines(body, events, now=assessed_at, max_age=window)
    prepared.requests_made = 1
    return prepared


def assess_nba_moneylines(
    payload: list[object],
    events: list[SportsEvent],
    *,
    now: datetime,
    max_age: timedelta,
) -> NbaOddsPreparation:
    """Join provider moneylines to canonical games by official team name and tip time."""

    from domain.nba_teams import team_by_official_name

    assessed_at = ensure_utc(now)
    rejections: list[NbaOddsRejection] = []
    quotes: list[OddsQuote] = []
    matched: list[str] = []
    for item in payload:
        if not isinstance(item, dict):
            rejections.append(NbaOddsRejection(reason="malformed_event", detail="provider event is not an object"))
            continue
        event = _match_nba_event(item, events, rejections, team_by_official_name)
        if event is None:
            continue
        provider_event_id = item.get("id") if isinstance(item.get("id"), str) else None
        quote_reasons: dict[str, int] = defaultdict(int)
        raw_quotes, _missing, _invalid = _event_quotes(event, item, quote_reasons)
        if quote_reasons["invalid_price"]:
            rejections.append(
                NbaOddsRejection(reason="invalid_price", provider_event_id=provider_event_id, detail="price was not American odds")
            )
        by_book: dict[str, list[RawOddsQuote]] = defaultdict(list)
        for raw in raw_quotes:
            if raw.market_type is not MarketType.MONEYLINE:
                rejections.append(
                    NbaOddsRejection(
                        reason="unexpected_market",
                        provider_event_id=raw.provider_event_id,
                        detail=raw.market_type.value,
                    )
                )
                continue
            by_book[raw.bookmaker].append(raw)
        kept_for_event = False
        for book, sides in by_book.items():
            present = {quote.side for quote in sides}
            if present != {SelectionSide.HOME, SelectionSide.AWAY}:
                rejections.append(
                    NbaOddsRejection(
                        reason="incomplete_market",
                        provider_event_id=provider_event_id,
                        detail=book,
                    )
                )
                continue
            fresh_sides = [quote for quote in sides if _is_fresh(quote.captured_at, assessed_at, max_age)]
            if len(fresh_sides) != 2:
                rejections.append(
                    NbaOddsRejection(
                        reason="stale_quote",
                        provider_event_id=provider_event_id,
                        detail=book,
                    )
                )
                continue
            try:
                quotes.extend(normalize_raw_quote(quote) for quote in fresh_sides)
            except Exception:
                rejections.append(
                    NbaOddsRejection(reason="invalid_price", provider_event_id=provider_event_id, detail=book)
                )
                continue
            kept_for_event = True
        if kept_for_event:
            matched.append(event.id)
    return NbaOddsPreparation(quotes=quotes, matched_event_ids=sorted(set(matched)), rejections=rejections)


def _match_nba_event(
    item: dict[str, object],
    events: list[SportsEvent],
    rejections: list[NbaOddsRejection],
    team_by_official_name: Callable[[str], object],
) -> SportsEvent | None:
    provider_id = item.get("id") if isinstance(item.get("id"), str) else None
    sport = item.get("sport_key")
    if sport not in (None, NBA_SPORT_KEY):
        rejections.append(NbaOddsRejection(reason="wrong_sport", provider_event_id=provider_id, detail=str(sport)))
        return None
    home_name = item.get("home_team") if isinstance(item.get("home_team"), str) else ""
    away_name = item.get("away_team") if isinstance(item.get("away_team"), str) else ""
    home = team_by_official_name(home_name)
    away = team_by_official_name(away_name)
    if home is None or away is None:
        rejections.append(
            NbaOddsRejection(reason="unknown_team", provider_event_id=provider_id, detail="official team name is required")
        )
        return None
    home_id = home.team_id
    away_id = away.team_id
    same = [event for event in events if event.home.id == home_id and event.away.id == away_id and event.sport is Sport.NBA]
    swapped = [event for event in events if event.home.id == away_id and event.away.id == home_id and event.sport is Sport.NBA]
    if not same and swapped:
        rejections.append(NbaOddsRejection(reason="home_away_swapped", provider_event_id=provider_id))
        return None
    if not same:
        rejections.append(NbaOddsRejection(reason="outside_nba_slate", provider_event_id=provider_id))
        return None
    commence_raw = item.get("commence_time") if isinstance(item.get("commence_time"), str) else None
    if commence_raw is None:
        rejections.append(NbaOddsRejection(reason="missing_commence_time", provider_event_id=provider_id))
        return None
    try:
        commence = _parse_time(commence_raw)
    except ValueError:
        rejections.append(NbaOddsRejection(reason="invalid_commence_time", provider_event_id=provider_id))
        return None
    timed = [event for event in same if abs(event.start_time - commence) <= KICKOFF_TOLERANCE]
    if len(timed) != 1:
        reason = "ambiguous_schedule_match" if len(timed) > 1 else "kickoff_mismatch"
        rejections.append(NbaOddsRejection(reason=reason, provider_event_id=provider_id))
        return None
    return timed[0]


def _unmatched(
    provider_event_id: str | None,
    away: str,
    home: str,
    commence: str | None,
    reason: str,
) -> UnmatchedProviderEvent:
    return UnmatchedProviderEvent(
        provider_event_id=provider_event_id if provider_event_id and _safe_token(provider_event_id) else None,
        away_team=away,
        home_team=home,
        commence_time=commence,
        reason=reason,
    )
