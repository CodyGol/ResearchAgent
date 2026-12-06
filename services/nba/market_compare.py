"""Compare an immutable Elo probability with pre-tipoff sportsbook prices.

Sportsbook fields never feed nba-elo-v1. A quote at or after the prediction
cutoff is not a comparable price, even when it is still before tipoff.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import team_by_official_name
from domain.sports import SportsDataError, ensure_utc
from services.nba.elo import ELO_VERSION
from services.nba.identity import IdentityLink
from services.nba.results import CompletedGame
from services.sports.odds import american_to_decimal, raw_implied_probability, remove_margin_proportional
from services.sports.odds_api import KICKOFF_TOLERANCE, NBA_SPORT_KEY
from services.sports.scoring import binary_brier_score, binary_log_loss

BLEND_VERSION = "nba-market-blend-v1"
HISTORICAL_CREDITS_PER_SNAPSHOT = 10


class BookSide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bookmaker: str
    american_odds: int
    captured_at: datetime
    source: str
    source_event_id: str


class BookPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bookmaker: str
    captured_at: datetime
    source: str
    source_event_id: str
    home_american: int
    away_american: int
    home_no_vig: Decimal
    away_no_vig: Decimal


class ComparisonRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    predicted_at: datetime
    model_version: str
    home_model_probability: Decimal
    away_model_probability: Decimal
    books: list[BookPrice]
    consensus_home_probability: Decimal
    consensus_away_probability: Decimal
    best_home_american: int
    best_home_bookmaker: str
    market_observed_at: datetime
    prediction_minus_observation_seconds: int
    home_won: bool
    blend_version: str = BLEND_VERSION
    blend_home_probability: Decimal


class ComparisonRejection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str | None
    reason: str


class MarketEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["measured", "not_measured"]
    games: int
    calculation_fixture: bool
    elo_brier: float | None = None
    elo_log_loss: float | None = None
    market_brier: float | None = None
    market_log_loss: float | None = None
    blend_brier: float | None = None
    blend_log_loss: float | None = None
    elo_improves_both_scores: bool = False
    profitability: None = None
    findings: list[str] = Field(default_factory=list)


class DisagreementSlice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    games: int
    mean_model_probability: float | None = None
    mean_market_probability: float | None = None
    observed_home_rate: float | None = None
    profitability: None = None


class OddsGap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_called: bool
    stored_nba_moneylines: int
    mapped_games: int
    mapped_games_inside_documented_archive: int
    unmapped_games_excluded: int
    distinct_tip_buckets: int
    estimated_credits_one_region_h2h: int
    comparable_games: int
    historical_path: str
    findings: list[str]


def historical_odds_path(snapshot_at: datetime) -> str:
    """Document the paid historical request. This does not call the network."""

    stamp = ensure_utc(snapshot_at).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        f"/v4/historical/sports/{NBA_SPORT_KEY}/odds"
        f"?regions=us&markets=h2h&oddsFormat=american&date={stamp}"
    )


def build_comparison(
    *,
    official_game_id: str,
    allowed_game_ids: set[str],
    predicted_at: datetime,
    tipoff: datetime,
    home_model_probability: Decimal,
    home_sides: list[BookSide],
    away_sides: list[BookSide],
    home_won: bool,
) -> tuple[ComparisonRecord | None, ComparisonRejection | None]:
    """Accept a two-sided pre-cutoff price. The model probability is stored unchanged."""

    if official_game_id not in allowed_game_ids:
        return None, ComparisonRejection(official_game_id=official_game_id, reason="unmapped_game")
    cutoff = ensure_utc(predicted_at)
    start = ensure_utc(tipoff)
    if cutoff >= start:
        return None, ComparisonRejection(official_game_id=official_game_id, reason="prediction_not_before_tipoff")
    books = _books(home_sides, away_sides, cutoff, start)
    if isinstance(books, ComparisonRejection):
        books.official_game_id = official_game_id
        return None, books
    if not books:
        return None, ComparisonRejection(official_game_id=official_game_id, reason="no_pre_cutoff_book")
    consensus = sum((book.home_no_vig for book in books), Decimal(0)) / Decimal(len(books))
    away_consensus = Decimal(1) - consensus
    best = max(books, key=lambda book: american_to_decimal(book.home_american))
    observed_at = max(book.captured_at for book in books)
    away_model = Decimal(1) - home_model_probability
    blend = ((home_model_probability + consensus) / Decimal(2)).quantize(Decimal("0.00000001"))
    return ComparisonRecord(
        official_game_id=official_game_id,
        predicted_at=cutoff,
        model_version=ELO_VERSION,
        home_model_probability=home_model_probability,
        away_model_probability=away_model.quantize(Decimal("0.00000001")),
        books=books,
        consensus_home_probability=consensus.quantize(Decimal("0.00000001")),
        consensus_away_probability=away_consensus.quantize(Decimal("0.00000001")),
        best_home_american=best.home_american,
        best_home_bookmaker=best.bookmaker,
        market_observed_at=observed_at,
        prediction_minus_observation_seconds=int((cutoff - observed_at).total_seconds()),
        home_won=home_won,
        blend_home_probability=blend,
    ), None


def match_official_game(
    *,
    home_name: str,
    away_name: str,
    commence_time: datetime,
    games_by_key: dict[str, CompletedGame],
    links: list[IdentityLink],
) -> tuple[str | None, str | None]:
    """Match a provider event to one official id by team ids and tipoff, not by name alone."""

    home = team_by_official_name(home_name)
    away = team_by_official_name(away_name)
    if home is None or away is None:
        return None, "unknown_team"
    start = ensure_utc(commence_time)
    matched = [
        link.official_game_id
        for link in links
        if (game := games_by_key.get(link.source_key)) is not None
        and game.home_id == home.team_id
        and game.away_id == away.team_id
        and abs(game.start_time - start) <= KICKOFF_TOLERANCE
    ]
    unique = set(matched)
    if len(unique) == 1:
        return matched[0], None
    if len(unique) > 1:
        return None, "ambiguous_game"
    return None, "no_official_game"


def evaluate_records(records: list[ComparisonRecord], *, calculation_fixture: bool) -> MarketEvaluation:
    """Score Elo, the consensus, and the blend on the same games. Empty input is not a result."""

    if not records:
        return MarketEvaluation(
            status="not_measured",
            games=0,
            calculation_fixture=calculation_fixture,
            findings=["No pre-cutoff sportsbook comparison is stored. Incremental value is not measured."],
        )
    elo_brier, elo_loss = _score(records, "elo")
    market_brier, market_loss = _score(records, "market")
    blend_brier, blend_loss = _score(records, "blend")
    improves = elo_brier < market_brier and elo_loss < market_loss
    label = "calculation fixture" if calculation_fixture else "stored comparisons"
    return MarketEvaluation(
        status="measured",
        games=len(records),
        calculation_fixture=calculation_fixture,
        elo_brier=elo_brier,
        elo_log_loss=elo_loss,
        market_brier=market_brier,
        market_log_loss=market_loss,
        blend_brier=blend_brier,
        blend_log_loss=blend_loss,
        elo_improves_both_scores=improves,
        findings=[
            f"Scored {len(records)} {label}.",
            "A lower Brier score is not a profit.",
            "nba-elo-v1 was not refit on these prices.",
        ],
    )


def disagreement_slices(records: list[ComparisonRecord]) -> list[DisagreementSlice]:
    if not records:
        return []
    groups: dict[str, list[ComparisonRecord]] = {}
    for record in records:
        gap = float(record.home_model_probability - record.consensus_home_probability)
        groups.setdefault(_gap_name(gap), []).append(record)
        groups.setdefault("home_favorite" if record.home_model_probability >= Decimal("0.5") else "home_underdog", []).append(record)
        groups.setdefault(_bucket(record.consensus_home_probability), []).append(record)
    slices: list[DisagreementSlice] = []
    for name in sorted(groups):
        sample = groups[name]
        slices.append(
            DisagreementSlice(
                name=name,
                games=len(sample),
                mean_model_probability=sum(float(item.home_model_probability) for item in sample) / len(sample),
                mean_market_probability=sum(float(item.consensus_home_probability) for item in sample) / len(sample),
                observed_home_rate=sum(1 for item in sample if item.home_won) / len(sample),
            )
        )
    return slices


def odds_gap(
    *,
    mapped_games: list[CompletedGame],
    unmapped_games: int,
    stored_nba_moneylines: int,
) -> OddsGap:
    buckets = {
        game.start_time.replace(minute=(game.start_time.minute // 5) * 5, second=0, microsecond=0)
        for game in mapped_games
    }
    credits = HISTORICAL_CREDITS_PER_SNAPSHOT * len(buckets)
    return OddsGap(
        provider_called=False,
        stored_nba_moneylines=stored_nba_moneylines,
        mapped_games=len(mapped_games),
        mapped_games_inside_documented_archive=len(mapped_games),
        unmapped_games_excluded=unmapped_games,
        distinct_tip_buckets=len(buckets),
        estimated_credits_one_region_h2h=credits,
        comparable_games=stored_nba_moneylines,
        historical_path=historical_odds_path(datetime(2025, 10, 21, 23, 0, tzinfo=timezone.utc)),
        findings=_gap_findings(len(mapped_games), unmapped_games, len(buckets), credits, stored_nba_moneylines),
    )


def _gap_findings(mapped: int, unmapped: int, buckets: int, credits: int, stored: int) -> list[str]:
    return [
        "The current NBA odds client requests /v4/sports/basketball_nba/odds. It does not request historical snapshots.",
        "The v4 guide describes GET /v4/historical/sports/{sport}/odds on paid plans, from 2020-06-06, at 10 credits for one region and one market.",
        "That guide says the returned snapshot is the closest one at or before the requested timestamp.",
        f"{mapped} mapped games have official ids and fall inside that documented archive window. {unmapped} unmapped games are excluded.",
        f"One h2h snapshot per distinct 5-minute tip bucket would be {buckets} requests and about {credits} credits. No request was sent.",
        f"Stored NBA moneylines usable for this comparison: {stored}. Comparable games: 0.",
        "The earlier 2026-05-13 archive date in the project notes describes the other odds host, not api.the-odds-api.com.",
    ]


def _books(
    home_sides: list[BookSide],
    away_sides: list[BookSide],
    cutoff: datetime,
    tipoff: datetime,
) -> list[BookPrice] | ComparisonRejection:
    away_by_book = {side.bookmaker: side for side in away_sides}
    accepted: list[BookPrice] = []
    rejected: list[str] = []
    for home in home_sides:
        captured = ensure_utc(home.captured_at)
        if captured >= tipoff:
            rejected.append("quote_after_tipoff")
            continue
        if captured > cutoff:
            rejected.append("quote_after_prediction_cutoff")
            continue
        away = away_by_book.get(home.bookmaker)
        if away is None or away.source != home.source or away.source_event_id != home.source_event_id:
            continue
        if ensure_utc(away.captured_at) != captured:
            continue
        if home.source == "synthetic" or home.source == "fixture":
            return ComparisonRejection(official_game_id=None, reason="synthetic_price")
        try:
            home_raw = raw_implied_probability(american_to_decimal(home.american_odds))
            away_raw = raw_implied_probability(american_to_decimal(away.american_odds))
            margin = remove_margin_proportional([home_raw, away_raw])
        except (SportsDataError, ValueError):
            rejected.append("invalid_price")
            continue
        if margin.fair_probabilities is None:
            rejected.append("margin_not_removed")
            continue
        accepted.append(
            BookPrice(
                bookmaker=home.bookmaker,
                captured_at=captured,
                source=home.source,
                source_event_id=home.source_event_id,
                home_american=home.american_odds,
                away_american=away.american_odds,
                home_no_vig=margin.fair_probabilities[0],
                away_no_vig=margin.fair_probabilities[1],
            )
        )
    if accepted:
        return accepted
    if "quote_after_tipoff" in rejected:
        return ComparisonRejection(official_game_id=None, reason="quote_after_tipoff")
    if "quote_after_prediction_cutoff" in rejected:
        return ComparisonRejection(official_game_id=None, reason="quote_after_prediction_cutoff")
    return ComparisonRejection(official_game_id=None, reason="incomplete_book")


def _score(records: list[ComparisonRecord], kind: Literal["elo", "market", "blend"]) -> tuple[float, float]:
    brier = 0.0
    loss = 0.0
    for record in records:
        if kind == "elo":
            probability = record.home_model_probability
        elif kind == "market":
            probability = record.consensus_home_probability
        else:
            probability = record.blend_home_probability
        outcome = 1 if record.home_won else 0
        brier += float(binary_brier_score(probability, outcome))
        loss += float(binary_log_loss(probability, outcome))
    return brier / len(records), loss / len(records)


def _gap_name(gap: float) -> str:
    if gap >= 0.05:
        return "model_higher_by_0.05"
    if gap <= -0.05:
        return "model_lower_by_0.05"
    return "within_0.05"


def _bucket(probability: Decimal) -> str:
    lower = min(int(float(probability) * 10), 9) / 10
    return f"market_{lower:.1f}-{lower + 0.1:.1f}"

