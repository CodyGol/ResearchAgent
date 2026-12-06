"""A small historical-odds pilot. Selection does not look at who won.

The locked 2026-27 test is not scored. nba-elo-v1 is not refit on prices.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import team_by_official_name
from domain.sports import SportsDataError, ensure_utc
from services.nba.diagnostics import period_map, replay_elo
from services.nba.elo import ELO_VERSION
from services.nba.identity import IdentityLink
from services.nba.market_compare import HISTORICAL_CREDITS_PER_SNAPSHOT, historical_odds_path
from services.nba.results import CompletedGame
from services.sports.odds import american_to_decimal, raw_implied_probability, remove_margin_proportional
from services.sports.odds_api import KICKOFF_TOLERANCE, NBA_SPORT_KEY, ODDS_API_ORIGIN
from services.sports.scoring import binary_brier_score, binary_log_loss

PILOT_SIZE = 40
TEAM_CAP = 3
WEIGHTS = (Decimal("0"), Decimal("0.25"), Decimal("0.5"), Decimal("0.75"), Decimal("1"))


class PilotGame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    source_key: str
    league_date: str
    start_time: str
    predicted_at: str
    snapshot_request: str
    home_id: str
    away_id: str
    home_name: str
    away_name: str
    home_probability: str
    rating_diff: str
    role: str
    rating_band: str


class PilotPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version: str = ELO_VERSION
    sample_size: int
    selection_rule: str
    games: list[PilotGame]
    snapshot_requests: list[str]
    expected_requests: int
    expected_credits: int
    endpoint: str
    credits_per_request: int = HISTORICAL_CREDITS_PER_SNAPSHOT


class PilotQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    bookmaker: str
    captured_at: datetime
    snapshot_timestamp: datetime
    source_event_id: str
    home_american: int
    away_american: int
    home_no_vig: Decimal
    away_no_vig: Decimal


class PilotRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    league_date: str
    home_id: str
    away_id: str
    home_won: bool
    model_version: str
    predicted_at: datetime
    home_elo_probability: Decimal
    away_elo_probability: Decimal
    quote_timestamp: datetime
    books: list[str]
    raw_odds: list[dict[str, object]]
    consensus_home_probability: Decimal
    elo_minus_consensus: Decimal
    prediction_minus_quote_seconds: int
    status: str


class PilotRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    reason: str


def select_pilot(
    games: list[CompletedGame],
    links: list[IdentityLink],
    *,
    size: int = PILOT_SIZE,
) -> PilotPlan:
    """Pick mapped 2025-26 games from pregame ratings. Outcomes are not an input."""

    by_key = {game.source_key: game for game in games}
    periods = {game.canonical_key: "history" for game in games}
    rows, _starts = replay_elo(games, periods)
    by_canonical = {row.canonical_key: row for row in rows}
    cells: dict[tuple[str, str, str], list[PilotGame]] = defaultdict(list)
    for link in links:
        game = by_key.get(link.source_key)
        row = None if game is None else by_canonical.get(game.canonical_key)
        if game is None or row is None or game.season_start_year != 2025:
            continue
        rating_diff = row.home_rating - row.away_rating
        role = "home_favorite" if row.probability >= Decimal("0.5") else "home_underdog"
        band = "large" if abs(rating_diff) >= Decimal("100") else "small"
        month = game.league_date.strftime("%Y-%m")
        cutoff = game.start_time - timedelta(seconds=1)
        cells[(month, role, band)].append(
            PilotGame(
                official_game_id=link.official_game_id,
                source_key=game.source_key,
                league_date=game.league_date.isoformat(),
                start_time=game.start_time.isoformat(),
                predicted_at=ensure_utc(cutoff).isoformat(),
                snapshot_request=_snapshot_stamp(cutoff),
                home_id=game.home_id,
                away_id=game.away_id,
                home_name=game.home_name,
                away_name=game.away_name,
                home_probability=format(row.probability, "f"),
                rating_diff=format(rating_diff, "f"),
                role=role,
                rating_band=band,
            )
        )
    for bucket in cells.values():
        bucket.sort(key=lambda item: (item.home_id, item.away_id, item.source_key))
    chosen = _fill(cells, size)
    stamps = sorted({item.snapshot_request for item in chosen})
    return PilotPlan(
        sample_size=len(chosen),
        selection_rule=(
            "Mapped 2025-26 games with at least 10 prior games for each team. "
            "Cells are month, pregame favorite or underdog, and absolute rating difference above or below 100. "
            "Games are ordered by team id and source key. A team appears at most three times. "
            "Final scores are not used."
        ),
        games=chosen,
        snapshot_requests=stamps,
        expected_requests=len(stamps),
        expected_credits=HISTORICAL_CREDITS_PER_SNAPSHOT * len(stamps),
        endpoint=f"{ODDS_API_ORIGIN}/v4/historical/sports/{NBA_SPORT_KEY}/odds",
    )


def parse_snapshot(
    document: object,
    game: CompletedGame,
    official_game_id: str,
    cutoff: datetime,
) -> tuple[list[PilotQuote], PilotRejection | None]:
    """Read one historical payload for one game. A late snapshot is rejected."""

    if not isinstance(document, dict):
        return [], PilotRejection(official_game_id=official_game_id, reason="malformed_snapshot")
    snapshot_at = _time(document.get("timestamp"))
    if snapshot_at is None:
        return [], PilotRejection(official_game_id=official_game_id, reason="missing_snapshot_timestamp")
    if snapshot_at > ensure_utc(cutoff):
        return [], PilotRejection(official_game_id=official_game_id, reason="snapshot_after_cutoff")
    events = document.get("data")
    if not isinstance(events, list):
        return [], PilotRejection(official_game_id=official_game_id, reason="malformed_snapshot")
    matched = [event for event in events if isinstance(event, dict) and _same_game(event, game)]
    if len(matched) != 1:
        reason = "ambiguous_market" if len(matched) > 1 else "game_not_in_snapshot"
        return [], PilotRejection(official_game_id=official_game_id, reason=reason)
    quotes: list[PilotQuote] = []
    for book in matched[0].get("bookmakers") or []:
        quote = _book_quote(book, matched[0], official_game_id, snapshot_at, cutoff, game.start_time)
        if quote is not None:
            quotes.append(quote)
    if not quotes:
        return [], PilotRejection(official_game_id=official_game_id, reason="incomplete_market")
    return quotes, None


def comparison_row(game: CompletedGame, official_game_id: str, probability: Decimal, quotes: list[PilotQuote]) -> PilotRow:
    cutoff = ensure_utc(game.start_time - timedelta(seconds=1))
    consensus = sum((quote.home_no_vig for quote in quotes), Decimal(0)) / Decimal(len(quotes))
    observed_at = max(quote.captured_at for quote in quotes)
    home = probability.quantize(Decimal("0.00000001"))
    market = consensus.quantize(Decimal("0.00000001"))
    return PilotRow(
        official_game_id=official_game_id,
        league_date=game.league_date.isoformat(),
        home_id=game.home_id,
        away_id=game.away_id,
        home_won=game.home_won,
        model_version=ELO_VERSION,
        predicted_at=cutoff,
        home_elo_probability=home,
        away_elo_probability=(Decimal(1) - home).quantize(Decimal("0.00000001")),
        quote_timestamp=observed_at,
        books=sorted({quote.bookmaker for quote in quotes}),
        raw_odds=[
            {
                "bookmaker": quote.bookmaker,
                "home_american": quote.home_american,
                "away_american": quote.away_american,
                "captured_at": quote.captured_at.isoformat(),
                "source_event_id": quote.source_event_id,
            }
            for quote in quotes
        ],
        consensus_home_probability=market,
        elo_minus_consensus=(home - market).quantize(Decimal("0.00000001")),
        prediction_minus_quote_seconds=int((cutoff - observed_at).total_seconds()),
        status="comparable",
    )


class HoldoutScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    games: int
    elo_brier: float | None = None
    elo_log_loss: float | None = None
    market_brier: float | None = None
    market_log_loss: float | None = None
    blend_brier: float | None = None
    blend_log_loss: float | None = None
    blend_weight: str | None = None
    elo_minus_market_brier: float | None = None
    brier_difference_low: float | None = None
    brier_difference_high: float | None = None
    elo_adds_information: bool = False


class PilotEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    early: HoldoutScore
    late: HoldoutScore
    segments: list[dict[str, object]] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)


def evaluate_pilot(rows: list[PilotRow]) -> PilotEvaluation:
    """Fit a blend weight on the earlier games and score it once on the later games."""

    ordered = sorted(rows, key=lambda row: (row.predicted_at, row.official_game_id))
    if len(ordered) < 8:
        empty = HoldoutScore(games=len(ordered))
        return PilotEvaluation(
            status="not_measured",
            early=empty,
            late=HoldoutScore(games=0),
            findings=["Fewer than 8 comparable games. Incremental value is not measured."],
        )
    cut = int(len(ordered) * 0.60)
    early_rows = ordered[:cut]
    late_rows = ordered[cut:]
    weight = _choose_weight(early_rows)
    early = _holdout(early_rows, weight)
    late = _holdout(late_rows, weight)
    late.elo_adds_information = bool(
        late.elo_brier is not None
        and late.market_brier is not None
        and late.elo_log_loss is not None
        and late.market_log_loss is not None
        and late.elo_brier < late.market_brier
        and late.elo_log_loss < late.market_log_loss
        and late.brier_difference_high is not None
        and late.brier_difference_high < 0
    )
    return PilotEvaluation(
        status="measured",
        early=early,
        late=late,
        segments=_segments(late_rows),
        findings=_findings(late),
    )


def load_plan_games(plan: PilotPlan, games: list[CompletedGame], links: list[IdentityLink]) -> list[tuple[PilotGame, CompletedGame]]:
    by_id = {link.official_game_id: link.source_key for link in links}
    by_key = {game.source_key: game for game in games}
    paired: list[tuple[PilotGame, CompletedGame]] = []
    for item in plan.games:
        game = by_key.get(by_id.get(item.official_game_id, ""))
        if game is not None:
            paired.append((item, game))
    return paired


def snapshot_url(stamp: str) -> str:
    """Path only. The caller adds the key outside any stored file."""

    return f"{ODDS_API_ORIGIN}{historical_odds_path(datetime.fromisoformat(stamp.replace('Z', '+00:00')))}"


def _fill(cells: dict[tuple[str, str, str], list[PilotGame]], size: int) -> list[PilotGame]:
    order = sorted(cells)
    chosen: list[PilotGame] = []
    seen: set[str] = set()
    counts: Counter[str] = Counter()
    cursor = {key: 0 for key in order}
    while len(chosen) < size:
        added = False
        for key in order:
            bucket = cells[key]
            while cursor[key] < len(bucket) and len(chosen) < size:
                candidate = bucket[cursor[key]]
                cursor[key] += 1
                if candidate.official_game_id in seen:
                    continue
                if counts[candidate.home_id] >= TEAM_CAP or counts[candidate.away_id] >= TEAM_CAP:
                    continue
                chosen.append(candidate)
                seen.add(candidate.official_game_id)
                counts[candidate.home_id] += 1
                counts[candidate.away_id] += 1
                added = True
                break
        if not added:
            break
    chosen.sort(key=lambda item: (item.predicted_at, item.official_game_id))
    return chosen


def _snapshot_stamp(cutoff: datetime) -> str:
    moment = ensure_utc(cutoff)
    floored = moment.replace(minute=(moment.minute // 5) * 5, second=0, microsecond=0)
    return floored.strftime("%Y-%m-%dT%H:%M:%SZ")


def _same_game(event: dict[str, object], game: CompletedGame) -> bool:
    home = team_by_official_name(str(event.get("home_team") or ""))
    away = team_by_official_name(str(event.get("away_team") or ""))
    commence = _time(event.get("commence_time"))
    if home is None or away is None or commence is None:
        return False
    return (
        home.team_id == game.home_id
        and away.team_id == game.away_id
        and abs(game.start_time - commence) <= KICKOFF_TOLERANCE
    )


def _book_quote(
    book: object,
    event: dict[str, object],
    official_game_id: str,
    snapshot_at: datetime,
    cutoff: datetime,
    tipoff: datetime,
) -> PilotQuote | None:
    if not isinstance(book, dict):
        return None
    name = book.get("key")
    if not isinstance(name, str) or not name.strip():
        return None
    markets = [market for market in book.get("markets") or [] if isinstance(market, dict) and market.get("key") == "h2h"]
    if len(markets) != 1:
        return None
    outcomes = markets[0].get("outcomes")
    if not isinstance(outcomes, list):
        return None
    prices: dict[str, int] = {}
    for outcome in outcomes:
        if not isinstance(outcome, dict) or not isinstance(outcome.get("name"), str):
            continue
        team = team_by_official_name(outcome["name"])
        price = outcome.get("price")
        if team is None or isinstance(price, bool) or not isinstance(price, int):
            continue
        prices[team.team_id] = price
    event_home = team_by_official_name(str(event.get("home_team") or ""))
    event_away = team_by_official_name(str(event.get("away_team") or ""))
    if event_home is None or event_away is None:
        return None
    if event_home.team_id not in prices or event_away.team_id not in prices:
        return None
    captured = _time(markets[0].get("last_update")) or _time(book.get("last_update"))
    if captured is None or captured > ensure_utc(cutoff) or captured >= ensure_utc(tipoff) or captured > snapshot_at:
        return None
    try:
        home_raw = raw_implied_probability(american_to_decimal(prices[event_home.team_id]))
        away_raw = raw_implied_probability(american_to_decimal(prices[event_away.team_id]))
        margin = remove_margin_proportional([home_raw, away_raw])
    except (SportsDataError, ValueError):
        return None
    if margin.fair_probabilities is None:
        return None
    event_id = event.get("id")
    return PilotQuote(
        official_game_id=official_game_id,
        bookmaker=name,
        captured_at=captured,
        snapshot_timestamp=snapshot_at,
        source_event_id=event_id if isinstance(event_id, str) else "",
        home_american=prices[event_home.team_id],
        away_american=prices[event_away.team_id],
        home_no_vig=margin.fair_probabilities[0],
        away_no_vig=margin.fair_probabilities[1],
    )


def _choose_weight(rows: list[PilotRow]) -> Decimal:
    best_weight = Decimal("0.5")
    best_brier: float | None = None
    best_loss: float | None = None
    for weight in WEIGHTS:
        brier, loss = _pair(rows, weight)
        if best_brier is None or brier < best_brier or (brier == best_brier and best_loss is not None and loss < best_loss):
            best_weight = weight
            best_brier = brier
            best_loss = loss
    return best_weight


def _holdout(rows: list[PilotRow], weight: Decimal) -> HoldoutScore:
    if not rows:
        return HoldoutScore(games=0)
    elo_brier, elo_loss = _pair(rows, Decimal("1"))
    market_brier, market_loss = _pair(rows, Decimal("0"))
    blend_brier, blend_loss = _pair(rows, weight)
    differences = [_squared(row.home_elo_probability, row.home_won) - _squared(row.consensus_home_probability, row.home_won) for row in rows]
    mean = sum(differences) / len(differences)
    low, high = _interval(differences)
    return HoldoutScore(
        games=len(rows),
        elo_brier=elo_brier,
        elo_log_loss=elo_loss,
        market_brier=market_brier,
        market_log_loss=market_loss,
        blend_brier=blend_brier,
        blend_log_loss=blend_loss,
        blend_weight=format(weight, "f"),
        elo_minus_market_brier=mean,
        brier_difference_low=low,
        brier_difference_high=high,
    )


def _segments(rows: list[PilotRow]) -> list[dict[str, object]]:
    groups: dict[str, list[PilotRow]] = defaultdict(list)
    for row in rows:
        gap = row.elo_minus_consensus
        if gap >= Decimal("0.05"):
            groups["elo_higher_by_0.05"].append(row)
        elif gap <= Decimal("-0.05"):
            groups["elo_lower_by_0.05"].append(row)
        else:
            groups["within_0.05"].append(row)
        groups["home_favorite" if row.home_elo_probability >= Decimal("0.5") else "home_underdog"].append(row)
    segments: list[dict[str, object]] = []
    for name in sorted(groups):
        sample = groups[name]
        elo_brier, elo_loss = _pair(sample, Decimal("1"))
        market_brier, market_loss = _pair(sample, Decimal("0"))
        differences = [_squared(row.home_elo_probability, row.home_won) - _squared(row.consensus_home_probability, row.home_won) for row in sample]
        low, high = _interval(differences)
        segments.append(
            {
                "name": name,
                "games": len(sample),
                "mean_elo": sum(float(row.home_elo_probability) for row in sample) / len(sample),
                "mean_market": sum(float(row.consensus_home_probability) for row in sample) / len(sample),
                "observed_home_rate": sum(1 for row in sample if row.home_won) / len(sample),
                "elo_brier": elo_brier,
                "market_brier": market_brier,
                "elo_log_loss": elo_loss,
                "market_log_loss": market_loss,
                "brier_difference_low": low,
                "brier_difference_high": high,
                "meaningful": high < 0 or low > 0,
            }
        )
    return segments


def _findings(late: HoldoutScore) -> list[str]:
    if late.games == 0 or late.elo_brier is None or late.market_brier is None:
        return ["The later slice has no comparable games."]
    lines = [
        f"Later slice: {late.games} games. Elo Brier {late.elo_brier:.4f}, market Brier {late.market_brier:.4f}.",
        f"The paired Brier difference interval is {late.brier_difference_low:.4f} to {late.brier_difference_high:.4f}.",
    ]
    if late.elo_adds_information:
        lines.append("On this later slice Elo has lower Brier and log loss, and the Brier interval excludes zero.")
    else:
        lines.append("This later slice does not show that Elo adds information beyond the sportsbook consensus.")
    lines.append("A lower score is not a profit.")
    return lines


def _pair(rows: list[PilotRow], weight: Decimal) -> tuple[float, float]:
    brier = 0.0
    loss = 0.0
    for row in rows:
        probability = weight * row.home_elo_probability + (Decimal(1) - weight) * row.consensus_home_probability
        probability = probability.quantize(Decimal("0.00000001"))
        outcome = 1 if row.home_won else 0
        brier += float(binary_brier_score(probability, outcome))
        loss += float(binary_log_loss(probability, outcome))
    return brier / len(rows), loss / len(rows)


def _squared(probability: Decimal, home_won: bool) -> float:
    return float(binary_brier_score(probability, 1 if home_won else 0))


def _interval(values: list[float]) -> tuple[float, float]:
    mean = sum(values) / len(values)
    if len(values) < 2:
        return mean, mean
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    half = 1.96 * (variance / len(values)) ** 0.5
    return mean - half, mean + half


def _time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n")
