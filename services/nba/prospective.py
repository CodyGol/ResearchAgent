"""Append-only pregame observations for nba-elo-v1 and the live market.

One current US moneyline request covers the slate. The historical odds
endpoint is not used. Kalshi prices stay out of the sportsbook consensus.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import NBA_TEAMS, team_by_kalshi_name, team_by_official_name, team_by_tricode, team_named_in
from domain.sports import EventStatus, Sport, SportsDataError, SportsEvent, ensure_utc
from services.kalshi.client import KalshiRejection, parse_orderbook, parse_trades
from services.kalshi.match import (
    ContractMatch,
    MatchRejection,
    _NOT_MONEYLINE,
    _TICKER,
    _ticker_date,
    match_contract,
)
from services.nba.elo import ELO_VERSION
from services.nba.market_pilot import PilotRow
from services.nba.predictions import IndependentPrediction
from services.sports.odds import american_to_decimal, raw_implied_probability, remove_margin_proportional
from services.sports.odds_api import NBA_SPORT_KEY, ODDS_API_ORIGIN

WINDOW_LEAD = timedelta(minutes=15)
WINDOW_TOLERANCE = timedelta(minutes=5)
QUOTE_MAX_LAG = timedelta(minutes=15)
# The live slate's commence_time is 10 minutes after NBA.com gameTimeUtc for every
# game observed on 2026-12-03. Same home and away teams are still required.
COMMENCE_TOLERANCE = timedelta(minutes=10)
CURRENT_CREDITS_PER_REQUEST = 1
CURRENT_ODDS_PATH = f"/v4/sports/{NBA_SPORT_KEY}/odds"


class ProspectiveObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_id: str
    official_game_id: str
    league_date: str
    home_id: str
    away_id: str
    tipoff: datetime
    kind: str
    market_type: str
    status: str
    window: str
    comparable: bool
    observed_at: datetime
    model_version: str | None = None
    home_probability: Decimal | None = None
    away_probability: Decimal | None = None
    predicted_at: datetime | None = None
    bookmaker: str | None = None
    home_american: int | None = None
    away_american: int | None = None
    home_no_vig: Decimal | None = None
    away_no_vig: Decimal | None = None
    best_home_american: int | None = None
    best_away_american: int | None = None
    provider_retrieved_at: datetime | None = None
    bookmaker_updated_at: datetime | None = None
    ticker: str | None = None
    yes_team_id: str | None = None
    yes_bid: Decimal | None = None
    no_bid: Decimal | None = None
    yes_ask: Decimal | None = None
    no_ask: Decimal | None = None
    yes_ask_size: Decimal | None = None
    no_ask_size: Decimal | None = None
    last_trade_yes: Decimal | None = None
    last_trade_at: datetime | None = None
    home_score: int | None = None
    away_score: int | None = None
    reconciled_at: datetime | None = None
    detail: str = ""


class CollectionRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    observed_at: datetime
    endpoint: str
    requests_made: int
    http_status: int | None = None
    credits_last: int | None = None
    credits_used: int | None = None
    credits_remaining: int | None = None
    events_returned: int = 0
    books_seen: list[str] = Field(default_factory=list)
    events_with_both_sides: int = 0
    events_with_bookmaker_timestamp: int = 0
    historical_endpoint_called: bool = False
    mode: str
    skip_reason: str | None = None


class LedgerRun(CollectionRun):
    """A run row as the collector and manual refresh now write it.

    The two extra fields have no typed column in migration 007. They travel in the row's `payload` JSON, which
    the insert function stores whole, so the schema is unchanged and `CollectionRun` still matches it exactly.
    Rows written before these fields existed validate unchanged.
    """

    #: When the request was actually sent. `observed_at` is the tick's start, shared by every attempt.
    requested_at: datetime | None = None
    #: 1 for the first request of a tick, 2 for its retry.
    attempt: int | None = None


class AppendLog:
    """Append-only JSONL. A repeated observation id is left untouched."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._ids = self._read_ids()

    def append(self, row: ProspectiveObservation | CollectionRun) -> str:
        body = row.model_dump(mode="json")
        identity = body.get("observation_id") or body.get("run_id")
        if not isinstance(identity, str) or not identity:
            raise ValueError("observation is missing an id")
        if identity in self._ids:
            return "duplicate"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        encoded = (json.dumps(body, separators=(",", ":")) + "\n").encode("utf-8")
        descriptor = os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
        try:
            # Held only for this line. The collector lock stays with the tick that is collecting.
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            remaining = encoded
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise OSError("journal write ended before the line was complete")
                remaining = remaining[written:]
            os.fsync(descriptor)
            _fsync_directory(self.path.parent)
        finally:
            os.close(descriptor)
        self._ids.add(identity)
        return "persisted"

    def observations(self) -> list[ProspectiveObservation]:
        rows: list[ProspectiveObservation] = []
        if not self.path.exists():
            return rows
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if "observation_id" in payload:
                rows.append(ProspectiveObservation.model_validate(payload))
        return rows

    def _read_ids(self) -> set[str]:
        found: set[str] = set()
        if not self.path.exists():
            return found
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            identity = payload.get("observation_id") or payload.get("run_id")
            if isinstance(identity, str):
                found.add(identity)
        return found


def read_journal(path: Path) -> bytes:
    """Read a stable snapshot. Appends wait until this shared lock is released."""

    if not path.is_file():
        return b""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        chunks: list[bytes] = []
        while True:
            block = os.read(descriptor, 1024 * 1024)
            if not block:
                break
            chunks.append(block)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _fsync_directory(directory: Path) -> bool:
    """Make a newly created journal entry durable. Some filesystems reject directory fsync."""

    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return False
    try:
        os.fsync(descriptor)
    except OSError:
        return False
    finally:
        os.close(descriptor)
    return True


def current_odds_url() -> str:
    """Current slate URL without a key. This is not the historical endpoint."""

    if "historical" in CURRENT_ODDS_PATH:
        raise RuntimeError("prospective collection cannot use the historical endpoint")
    return f"{ODDS_API_ORIGIN}{CURRENT_ODDS_PATH}"


def window_name(now: datetime, tipoff: datetime) -> str:
    start, end = _bounds(tipoff)
    moment = ensure_utc(now)
    if moment < start:
        return "before_window"
    if moment > end:
        return "after_window"
    return "inside"


def select_games(events: list[SportsEvent], now: datetime, *, audit_when_empty: bool) -> tuple[list[SportsEvent], str]:
    """Games inside the 15-minute window, or the next slate when none are due."""

    moment = ensure_utc(now)
    future = [
        event
        for event in events
        if event.sport.value == "nba"
        and event.status is EventStatus.SCHEDULED
        and ensure_utc(event.start_time) > moment
        and event.provider_ids.get("nba")
    ]
    inside = [event for event in future if window_name(moment, event.start_time) == "inside"]
    if inside:
        return sorted(inside, key=lambda event: event.start_time), "window"
    if audit_when_empty and future:
        return sorted(future, key=lambda event: event.start_time), "outside_window_audit"
    return [], "idle"


def needs_odds_request(mode: str, observations: list[ProspectiveObservation], game_ids: set[str]) -> bool:
    """One request per due window. An idle clock and a repeated audit do not call the provider."""

    if mode == "idle" or not game_ids:
        return False
    if mode == "window":
        captured = {
            row.official_game_id
            for row in observations
            if row.kind == "sportsbook" and row.window == "inside" and row.official_game_id in game_ids
        }
        return captured != game_ids
    return not any(row.kind == "sportsbook" for row in observations)


def build_observations(
    events: list[SportsEvent],
    odds_payload: list[object] | None,
    predictions: dict[str, IndependentPrediction],
    contracts: dict[str, ContractMatch],
    order_books: dict[str, object],
    trades: dict[str, object],
    now: datetime,
) -> list[ProspectiveObservation]:
    """Pair each official game with its own model, books, and Kalshi book."""

    moment = ensure_utc(now)
    rows: list[ProspectiveObservation] = []
    for event in events:
        game_id = str(event.provider_ids.get("nba"))
        prediction = predictions.get(game_id)
        if prediction is None or prediction.model_version != ELO_VERSION:
            rows.append(_missing_model(event, moment))
            cutoff = moment
        else:
            rows.append(_model_row(event, prediction, moment))
            cutoff = prediction.predicted_at
        matched, match_reason = _match_odds(odds_payload or [], event)
        books = [] if matched is None else _books(event, matched, cutoff, moment)
        if matched is None:
            rows.append(_empty_book(event, moment, match_reason))
        elif not books:
            rows.append(_empty_book(event, moment, "incomplete_market"))
        else:
            rows.extend(books)
            rows.append(_consensus(event, books, moment))
        paired = _contract_list(contracts.get(game_id))
        if not paired:
            rows.extend(_kalshi(event, None, None, None, moment))
        for contract in paired:
            rows.extend(
                _kalshi(
                    event,
                    contract,
                    order_books.get(contract.ticker, order_books.get(game_id)),
                    trades.get(contract.ticker, trades.get(game_id)),
                    moment,
                )
            )
    return rows


def resolve_contract(market: object, events: list[SportsEvent], *, expected_series: str) -> ContractMatch | MatchRejection:
    """Use the strict matcher, then a city title that identifies exactly one team."""

    matched = match_contract(market, events, expected_series=expected_series)
    if isinstance(matched, ContractMatch) or not isinstance(market, dict):
        return matched
    ticker = market.get("ticker") if isinstance(market.get("ticker"), str) else ""
    parsed = _TICKER.fullmatch(ticker)
    series = expected_series.strip().upper()
    if parsed is None or parsed.group("series") != series:
        return matched
    left = team_by_tricode(parsed.group("left"))
    right = team_by_tricode(parsed.group("right"))
    yes = team_by_tricode(parsed.group("yes"))
    title = _unique_title(market.get("yes_sub_title") if isinstance(market.get("yes_sub_title"), str) else "")
    rules = market.get("rules_primary") if isinstance(market.get("rules_primary"), str) else ""
    folded = " ".join(rules.casefold().split())
    if left is None or right is None or yes is None or title is None or title.team_id != yes.team_id:
        return matched
    if yes.team_id not in {left.team_id, right.team_id} or not _rules_allow(folded, left, right):
        return matched
    game_date = _ticker_date(parsed.group("yy"), parsed.group("mon"), parsed.group("dd"))
    candidates = [
        event
        for event in events
        if event.sport is Sport.NBA
        and event.game_date == game_date
        and {event.home.id, event.away.id} == {left.team_id, right.team_id}
    ]
    if game_date is None or len(candidates) != 1:
        return matched
    no_team = right if yes.team_id == left.team_id else left
    status = market.get("status") if isinstance(market.get("status"), str) else ""
    if not status:
        return matched
    event_ticker = market.get("event_ticker") if isinstance(market.get("event_ticker"), str) else ""
    secondary = market.get("rules_secondary") if isinstance(market.get("rules_secondary"), str) else ""
    return ContractMatch(
        ticker=ticker,
        event_ticker=event_ticker,
        series_ticker=series,
        sports_event_id=candidates[0].id,
        yes_team_id=yes.team_id,
        no_team_id=no_team.team_id,
        game_date=game_date,
        status=status,
        rules_primary=rules.strip(),
        rules_secondary=secondary.strip(),
        close_time=None,
    )


def slate_audit(payload: list[object]) -> dict[str, object]:
    """Count what one current-slate response contains. Prices are not copied."""

    books: set[str] = set()
    both = 0
    stamped = 0
    for event in payload:
        if not isinstance(event, dict):
            continue
        complete = False
        saw_stamp = False
        for book in event.get("bookmakers") or []:
            if not isinstance(book, dict) or not isinstance(book.get("key"), str):
                continue
            books.add(book["key"])
            markets = [item for item in book.get("markets") or [] if isinstance(item, dict) and item.get("key") == "h2h"]
            if len(markets) != 1:
                continue
            outcomes = markets[0].get("outcomes")
            names = [item.get("name") for item in outcomes if isinstance(item, dict)] if isinstance(outcomes, list) else []
            if len(names) >= 2:
                complete = True
            if _time(markets[0].get("last_update")) or _time(book.get("last_update")):
                saw_stamp = True
        both += int(complete)
        stamped += int(saw_stamp)
    return {
        "events_returned": sum(isinstance(event, dict) for event in payload),
        "books_seen": sorted(books),
        "events_with_both_sides": both,
        "events_with_bookmaker_timestamp": stamped,
    }


def comparable_rows(observations: list[ProspectiveObservation], outcomes: dict[str, bool]) -> list[PilotRow]:
    """Valid Elo and sportsbook pairs whose official game has a final result."""

    by_game: dict[str, list[ProspectiveObservation]] = {}
    for row in observations:
        by_game.setdefault(row.official_game_id, []).append(row)
    built: list[PilotRow] = []
    for game_id, rows in by_game.items():
        if game_id not in outcomes:
            continue
        model = next((row for row in rows if row.kind == "model" and row.comparable and row.home_probability is not None), None)
        consensus = next((row for row in rows if row.kind == "consensus" and row.comparable and row.home_no_vig is not None), None)
        if model is None or consensus is None or model.predicted_at is None or consensus.bookmaker_updated_at is None:
            continue
        if consensus.bookmaker_updated_at > model.predicted_at:
            continue
        home = model.home_probability
        market = consensus.home_no_vig
        assert home is not None and market is not None and model.away_probability is not None
        built.append(
            PilotRow(
                official_game_id=game_id,
                league_date=model.league_date,
                home_id=model.home_id,
                away_id=model.away_id,
                home_won=outcomes[game_id],
                model_version=model.model_version or ELO_VERSION,
                predicted_at=model.predicted_at,
                home_elo_probability=home,
                away_elo_probability=model.away_probability,
                quote_timestamp=consensus.bookmaker_updated_at,
                books=[row.bookmaker or "" for row in rows if row.kind == "sportsbook" and row.comparable],
                raw_odds=[],
                consensus_home_probability=market,
                elo_minus_consensus=home - market,
                prediction_minus_quote_seconds=int((model.predicted_at - consensus.bookmaker_updated_at).total_seconds()),
                status="comparable",
            )
        )
    return built


def summarize(observations: list[ProspectiveObservation], runs: list[CollectionRun]) -> dict[str, object]:
    teams = sorted({row.home_id for row in observations} | {row.away_id for row in observations})
    months = sorted({row.league_date[:7] for row in observations})
    return {
        "games": len({row.official_game_id for row in observations}),
        "model_rows": sum(row.kind == "model" for row in observations),
        "sportsbook_rows": sum(row.kind == "sportsbook" for row in observations),
        "kalshi_rows": sum(row.kind == "kalshi" for row in observations),
        "valid_comparisons": len(
            {
                row.official_game_id
                for row in observations
                if row.kind == "consensus" and row.comparable
            }
            & {
                row.official_game_id
                for row in observations
                if row.kind == "model" and row.comparable
            }
        ),
        "statuses": dict(Counter(row.status for row in observations)),
        "requests_made": sum(run.requests_made for run in runs),
        "credits_consumed": sum(run.credits_last or 0 for run in runs),
        "historical_calls": sum(run.historical_endpoint_called for run in runs),
        "teams": teams,
        "months": months,
        "market_types": sorted({row.market_type for row in observations}),
    }


def _model_row(event: SportsEvent, prediction: IndependentPrediction, now: datetime) -> ProspectiveObservation:
    window = window_name(now, event.start_time)
    issued = prediction.status == "issued" and prediction.home_win_probability is not None
    status = "valid" if issued and window == "inside" else "abstained" if not issued else "outside_window"
    return _row(
        event,
        kind="model",
        market_type="elo",
        status=status,
        window=window,
        comparable=status == "valid",
        observed_at=now,
        model_version=prediction.model_version,
        home_probability=prediction.home_win_probability,
        away_probability=prediction.away_win_probability,
        predicted_at=prediction.predicted_at,
        parts=("model", prediction.model_version, prediction.predicted_at.isoformat(), status, prediction.home_win_probability),
    )


def _books(event: SportsEvent, item: dict[str, object], cutoff: datetime, now: datetime) -> list[ProspectiveObservation]:
    window = window_name(now, event.start_time)
    rows: list[ProspectiveObservation] = []
    for book in item.get("bookmakers") or []:
        parsed = _one_book(event, item, book, cutoff, now, window)
        if parsed is not None:
            rows.append(parsed)
    return rows


def _one_book(
    event: SportsEvent,
    item: dict[str, object],
    book: object,
    cutoff: datetime,
    now: datetime,
    window: str,
) -> ProspectiveObservation | None:
    if not isinstance(book, dict) or not isinstance(book.get("key"), str):
        return None
    markets = [market for market in book.get("markets") or [] if isinstance(market, dict) and market.get("key") == "h2h"]
    if len(markets) != 1 or not isinstance(markets[0].get("outcomes"), list):
        return _empty_book(event, now, "incomplete_market", bookmaker=book.get("key"))
    prices: dict[str, int] = {}
    for outcome in markets[0]["outcomes"]:
        if not isinstance(outcome, dict):
            continue
        team = team_by_official_name(str(outcome.get("name") or ""))
        if team is None or team.team_id not in {event.home.id, event.away.id}:
            continue
        price = _american(outcome.get("price"))
        if price is None:
            return _empty_book(event, now, "invalid_odds", bookmaker=str(book.get("key")))
        prices[team.team_id] = price
    home_id = event.home.id
    away_id = event.away.id
    if home_id not in prices or away_id not in prices:
        return _empty_book(event, now, "incomplete_market", bookmaker=str(book.get("key")))
    captured = _time(markets[0].get("last_update")) or _time(book.get("last_update"))
    status = _quote_status(captured, cutoff, event.start_time, window)
    home_no_vig = None
    away_no_vig = None
    if status in {"valid", "outside_window"}:
        try:
            margin = remove_margin_proportional(
                [
                    raw_implied_probability(american_to_decimal(prices[home_id])),
                    raw_implied_probability(american_to_decimal(prices[away_id])),
                ]
            )
        except (SportsDataError, ValueError):
            margin = None
        if margin is None or margin.fair_probabilities is None:
            status = "incomplete_market"
        else:
            home_no_vig, away_no_vig = margin.fair_probabilities
            if abs((home_no_vig + away_no_vig) - Decimal(1)) > Decimal("0.000000001"):
                status = "novig_sum"
                home_no_vig = None
                away_no_vig = None
    return _row(
        event,
        kind="sportsbook",
        market_type="h2h",
        status=status,
        window=window,
        comparable=status == "valid",
        observed_at=now,
        bookmaker=str(book.get("key")),
        home_american=prices[home_id],
        away_american=prices[away_id],
        home_no_vig=home_no_vig,
        away_no_vig=away_no_vig,
        provider_retrieved_at=now,
        bookmaker_updated_at=captured,
        parts=("sportsbook", book.get("key"), captured.isoformat() if captured else "", status, prices[home_id], prices[away_id]),
    )


def _consensus(event: SportsEvent, books: list[ProspectiveObservation], now: datetime) -> ProspectiveObservation:
    usable = [book for book in books if book.home_no_vig is not None and book.home_american is not None and book.away_american is not None]
    valid = [book for book in usable if book.status == "valid"]
    priced = [book for book in usable if book.status in {"valid", "outside_window"}]
    source = valid or priced
    status = "valid" if valid else "outside_window" if priced else books[0].status if books else "incomplete_market"
    home_values = [book.home_no_vig for book in source if book.home_no_vig is not None]
    home_no_vig = None if not home_values else (sum(home_values, Decimal(0)) / Decimal(len(home_values))).quantize(Decimal("0.00000001"))
    away_no_vig = None if home_no_vig is None else (Decimal(1) - home_no_vig).quantize(Decimal("0.00000001"))
    newest = max((book.bookmaker_updated_at for book in source if book.bookmaker_updated_at is not None), default=None)
    return _row(
        event,
        kind="consensus",
        market_type="h2h",
        status=status,
        window=window_name(now, event.start_time),
        comparable=status == "valid",
        observed_at=now,
        bookmaker="consensus",
        home_no_vig=home_no_vig,
        away_no_vig=away_no_vig,
        best_home_american=_best(usable, "home_american"),
        best_away_american=_best(usable, "away_american"),
        provider_retrieved_at=now,
        bookmaker_updated_at=newest,
        parts=("consensus", status, newest.isoformat() if newest else "", home_no_vig),
    )


def _kalshi(
    event: SportsEvent,
    contract: ContractMatch | None,
    book_payload: object,
    trade_payload: object,
    now: datetime,
) -> list[ProspectiveObservation]:
    window = window_name(now, event.start_time)
    if isinstance(book_payload, dict) and book_payload.get("error") == "request_failed":
        return [_empty_kalshi(event, now, "kalshi_request_failed", ticker=None if contract is None else contract.ticker)]
    if contract is None or book_payload is None:
        return [_empty_kalshi(event, now, "kalshi_unmatched")]
    parsed = parse_orderbook(contract.ticker, book_payload, captured_at=now)
    if isinstance(parsed, KalshiRejection):
        return [_empty_kalshi(event, now, parsed.reason, ticker=contract.ticker, yes_team_id=contract.yes_team_id)]
    prints, _rejections = parse_trades(contract.ticker, trade_payload or {"trades": []})
    last = max(prints, key=lambda item: item.traded_at) if prints else None
    status = "valid" if window == "inside" else "outside_window"
    return [
        _row(
            event,
            kind="kalshi",
            market_type="kalshi",
            status=status,
            window=window,
            comparable=False,
            observed_at=now,
            ticker=contract.ticker,
            yes_team_id=contract.yes_team_id,
            yes_bid=parsed.yes_bid_dollars,
            no_bid=parsed.no_bid_dollars,
            yes_ask=parsed.yes_ask_dollars,
            no_ask=parsed.no_ask_dollars,
            yes_ask_size=parsed.yes_ask_size,
            no_ask_size=parsed.yes_bid_size,
            last_trade_yes=None if last is None else last.yes_price_dollars,
            last_trade_at=None if last is None else last.traded_at,
            bookmaker_updated_at=parsed.captured_at,
            parts=("kalshi", contract.ticker, now.isoformat(), parsed.yes_ask_dollars, None if last is None else last.trade_id),
        )
    ]


def _quote_status(captured: datetime | None, cutoff: datetime, tipoff: datetime, window: str) -> str:
    if captured is None:
        return "missing_bookmaker_timestamp"
    captured = ensure_utc(captured)
    if captured >= ensure_utc(tipoff):
        return "quote_after_tipoff"
    if captured > ensure_utc(cutoff):
        return "quote_after_cutoff"
    if window != "inside":
        return "outside_window"
    if captured < ensure_utc(cutoff) - QUOTE_MAX_LAG:
        return "stale_for_window"
    return "valid"


def _match_odds(payload: list[object], event: SportsEvent) -> tuple[dict[str, object] | None, str]:
    same: list[dict[str, object]] = []
    swapped: list[dict[str, object]] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("sport_key") not in (None, NBA_SPORT_KEY):
            continue
        home = team_by_official_name(str(item.get("home_team") or ""))
        away = team_by_official_name(str(item.get("away_team") or ""))
        commence = _time(item.get("commence_time"))
        if home is None or away is None or commence is None:
            continue
        if abs(event.start_time - commence) > COMMENCE_TOLERANCE:
            continue
        if home.team_id == event.home.id and away.team_id == event.away.id:
            same.append(item)
        elif home.team_id == event.away.id and away.team_id == event.home.id:
            swapped.append(item)
    if len(same) > 1 or (not same and len(swapped) > 1):
        return None, "ambiguous_market"
    if len(same) == 1:
        return same[0], "matched"
    if len(swapped) == 1:
        return None, "home_away_swapped"
    return None, "odds_unmatched"


def _missing_model(event: SportsEvent, now: datetime) -> ProspectiveObservation:
    return _row(
        event,
        kind="model",
        market_type="elo",
        status="model_missing",
        window=window_name(now, event.start_time),
        comparable=False,
        observed_at=now,
        model_version=ELO_VERSION,
        detail="no nba-elo-v1 prediction was supplied",
        parts=("model", "missing", now.isoformat()),
    )


def _empty_book(event: SportsEvent, now: datetime, status: str, bookmaker: str | None = None) -> ProspectiveObservation:
    return _row(
        event,
        kind="sportsbook",
        market_type="h2h",
        status=status,
        window=window_name(now, event.start_time),
        comparable=False,
        observed_at=now,
        bookmaker=bookmaker,
        provider_retrieved_at=now,
        parts=("sportsbook", bookmaker or "", status),
    )


def _empty_kalshi(
    event: SportsEvent,
    now: datetime,
    status: str,
    ticker: str | None = None,
    yes_team_id: str | None = None,
) -> ProspectiveObservation:
    return _row(
        event,
        kind="kalshi",
        market_type="kalshi",
        status=status,
        window=window_name(now, event.start_time),
        comparable=False,
        observed_at=now,
        ticker=ticker,
        yes_team_id=yes_team_id,
        parts=("kalshi", ticker or "", status),
    )


def _row(event: SportsEvent, *, parts: tuple[object, ...], **fields: object) -> ProspectiveObservation:
    game_id = str(event.provider_ids.get("nba"))
    identity = _identity(game_id, fields["observed_at"], *parts)
    return ProspectiveObservation(
        observation_id=identity,
        official_game_id=game_id,
        league_date=event.game_date.isoformat() if event.game_date else "",
        home_id=event.home.id,
        away_id=event.away.id,
        tipoff=ensure_utc(event.start_time),
        **fields,
    )


def _best(books: list[ProspectiveObservation], field: str) -> int | None:
    choice: int | None = None
    for book in books:
        price = getattr(book, field)
        if not isinstance(price, int):
            continue
        if choice is None or american_to_decimal(price) > american_to_decimal(choice):
            choice = price
    return choice


def _bounds(tipoff: datetime) -> tuple[datetime, datetime]:
    target = ensure_utc(tipoff) - WINDOW_LEAD
    return target - WINDOW_TOLERANCE, target + WINDOW_TOLERANCE


def _american(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value != 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value != 0 else None
    return None


def _time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _unique_title(title: str) -> object:
    official = team_by_kalshi_name(title)
    if official is not None:
        return official
    folded = " ".join(title.casefold().split())
    if not folded:
        return None
    matches = [team for team in NBA_TEAMS if team.official_name.casefold().startswith(folded + " ")]
    if len(matches) == 1:
        return matches[0]
    return None


def _city_token(team: object) -> str | None:
    words = team.official_name.casefold().split()
    for end in range(1, len(words)):
        token = " ".join(words[:end])
        matches = [item for item in NBA_TEAMS if item.official_name.casefold().startswith(token + " ")]
        if len(matches) == 1:
            return token
    return None


def _rules_allow(folded: str, left: object, right: object) -> bool:
    if "win" not in folded and "winner" not in folded:
        return False
    if any(token in folded for token in _NOT_MONEYLINE):
        return False
    allowed = {left.team_id, right.team_id}
    for team in (left, right):
        token = _city_token(team)
        if token is None:
            # No city is unique to this team (the two Los Angeles teams): require its official name or Kalshi alias.
            if not team_named_in(folded, team):
                return False
        elif token not in folded:
            return False
    for team in NBA_TEAMS:
        if team.team_id in allowed:
            continue
        token = _city_token(team)
        if token is None:
            if team_named_in(folded, team):
                return False
        elif token in folded:
            return False
    return True


def _contract_list(value: object) -> list[ContractMatch]:
    if isinstance(value, ContractMatch):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, ContractMatch)]
    return []


def _identity(*parts: object) -> str:
    text = "|".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]
