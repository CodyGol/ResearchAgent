"""Read-only game detail for one official NBA id.

Prices come from the append-only journal. Records come from completed games
that started before tipoff. Nothing is fetched from a provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from domain.nba_teams import team_by_tricode
from domain.sports import ensure_utc
from services.nba.matchup_compute import MatchupInputs, RestIndex, build_snapshot, line_movement, slate_date
from services.nba.kalshi_fees import BASIS as KALSHI_FEE_BASIS, fee_text
from services.nba.matchup_models import MatchupSnapshot
from services.nba.prospective import ProspectiveObservation
from services.nba.results import CompletedGame, load_result_file
from services.sports.odds import american_to_decimal

ROOT = Path(__file__).resolve().parents[2]
OBSERVATION_PATH = ROOT / "data" / "nba" / "prospective" / "observations.jsonl"
RESULTS_PATH = ROOT / "data" / "nba" / "bref_completed_games.json"
CONSENSUS_METHOD = (
    "Each included book's two-way moneyline is converted to implied probabilities. "
    "Overround is removed in proportion to those probabilities. "
    "The sportsbook consensus is the unweighted mean of the resulting home probabilities. "
    "The away probability is one minus that mean. "
    "Only quotes with status valid and window inside are included. "
    "This is not a sharp-weighted consensus."
)
SPREAD_REASON = "No spread line or spread price is stored for this game."


class GameNotFound(LookupError):
    """The journal has no row for this official id."""


class RecordView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wins: int
    losses: int
    points_scored: int
    points_allowed: int
    home_wins: int
    home_losses: int
    away_wins: int
    away_losses: int


class RecentGameView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_key: str
    identity_note: str
    league_date: str
    start_time: str
    opponent_id: str
    opponent_name: str
    location: str
    points_scored: int
    points_allowed: int
    result: str


class TeamView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_id: str
    tricode: str
    name: str
    season_start_year: int
    form_available: bool = True
    record: RecordView | None = None
    last_five: list[str] = Field(default_factory=list)
    last_ten: list[RecentGameView] = Field(default_factory=list)
    rest_days: int | None = None
    back_to_back: bool | None = None
    games_counted: int | None = None


class BookView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bookmaker: str
    home_american: int | None
    away_american: int | None
    home_no_vig: str | None
    away_no_vig: str | None
    status: str
    window: str
    included_in_consensus: bool
    bookmaker_updated_at: str | None
    observed_at: str


class PriceView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bookmaker: str
    american: int


class ConsensusView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    reason: str | None
    home_probability: str | None
    away_probability: str | None
    book_count: int
    bookmakers: list[str]
    method: str
    observed_at: str | None
    bookmaker_updated_at: str | None


class SpreadView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    reason: str


class KalshiContractView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str | None
    yes_team_id: str | None
    status: str
    window: str
    yes_bid: str | None
    yes_ask: str | None
    no_bid: str | None
    no_ask: str | None
    yes_ask_size: str | None
    no_ask_size: str | None
    last_trade_yes: str | None
    last_trade_at: str | None
    observed_at: str
    executable: bool


class MovementView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_at: str
    source_at: str | None
    kind: str
    window: str
    status: str
    label: str
    classification: str
    home_american: int | None = None
    away_american: int | None = None
    home_no_vig: str | None = None
    yes_ask: str | None = None
    last_trade_yes: str | None = None


class ModelView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    version: str | None
    home_probability: str | None
    away_probability: str | None
    generated_at: str | None
    observed_at: str | None
    window: str | None
    status: str | None
    label: str


class MarketsView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    moneylines: list[BookView]
    best_home: PriceView | None
    best_away: PriceView | None
    consensus: ConsensusView
    spreads: SpreadView


class MatchupView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rest_days: dict[str, int | None]
    back_to_back: dict[str, bool | None]


class HistoryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    away_recent: list[RecentGameView]
    home_recent: list[RecentGameView]
    head_to_head: list[RecentGameView]


class GameHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    away_team_id: str
    home_team_id: str
    away_name: str
    home_name: str
    league_date: str
    tipoff: str
    status: str
    home_score: int | None
    away_score: int | None


class ScheduleGame(BaseModel):
    """One official game from the schedule snapshot. Markets are not required."""

    model_config = ConfigDict(extra="forbid")

    official_game_id: str
    league_date: str
    tipoff: datetime
    home_id: str
    away_id: str
    status: str
    home_score: int | None = None
    away_score: int | None = None
    season_type: str | None = None


class MarketSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    freshness: str
    observed_at: str | None
    consensus_home: str | None = None
    consensus_away: str | None = None
    book_count: int = 0
    kalshi_home_ask: str | None = None
    kalshi_away_ask: str | None = None
    kalshi_observed_at: str | None = None
    latest_home: str | None = None
    latest_away: str | None = None
    latest_observed_at: str | None = None
    latest_window: str | None = None
    latest_book_count: int = 0
    latest_kalshi_home_ask: str | None = None
    latest_kalshi_away_ask: str | None = None
    #: When the Kalshi book above was observed. It can differ from ``latest_observed_at`` (the consensus time).
    latest_kalshi_observed_at: str | None = None
    #: Estimated Kalshi taker fee per contract, in dollars, for the ask beside it (one contract; see kalshi_fees).
    kalshi_home_fee: str | None = None
    kalshi_away_fee: str | None = None
    latest_kalshi_home_fee: str | None = None
    latest_kalshi_away_fee: str | None = None
    #: Present only when at least one fee above is. The multiplier M, the contract count C, and "estimated".
    kalshi_fee_multiplier: str | None = None
    kalshi_fee_contracts: int | None = None
    kalshi_fee_basis: str | None = None


class GameView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game: GameHeader
    teams: dict[str, TeamView]
    matchup: MatchupView
    markets: MarketsView
    kalshi: list[KalshiContractView]
    history: HistoryView
    model: ModelView
    notes: list[str] = Field(default_factory=list)
    #: Additive. Rest, line movement, efficiency, four factors, injuries. Parts are null when not stored.
    matchup_snapshot: MatchupSnapshot | None = None
    #: Additive. The same market block the slate serves, so the detail page and the cards compare the same numbers.
    market: MarketSnapshot | None = None


def build_game_view(
    official_id: str,
    observations: list[ProspectiveObservation],
    results: list[CompletedGame] | None,
    *,
    schedule: ScheduleGame | None = None,
    now: datetime | None = None,
    rest_index: RestIndex | None = None,
    matchup: MatchupInputs | None = None,
) -> GameView:
    """Assemble one game. The schedule identifies the game. Markets are optional."""

    rows = [row for row in observations if row.official_game_id == official_id]
    if schedule is None and not rows:
        raise GameNotFound(official_id)
    if schedule is not None:
        home_id = schedule.home_id
        away_id = schedule.away_id
        league_date = schedule.league_date
        tipoff = ensure_utc(schedule.tipoff)
    else:
        anchor = _anchor(rows)
        home_id = anchor.home_id
        away_id = anchor.away_id
        league_date = anchor.league_date
        tipoff = ensure_utc(anchor.tipoff)
    moment = ensure_utc(now or datetime.now(timezone.utc))
    season = _season_start(date.fromisoformat(league_date))
    if results is None:
        home = _unavailable_team(home_id, season)
        away = _unavailable_team(away_id, season)
        meetings: list[RecentGameView] = []
    else:
        history_games = _with_earlier_finals(results, observations, tipoff)
        home = _team_view(home_id, season, _prior_games(history_games, home_id, tipoff, season), league_date)
        away = _team_view(away_id, season, _prior_games(history_games, away_id, tipoff, season), league_date)
        meetings = _meetings(history_games, home_id, away_id, tipoff)
    books = [_book(row) for row in rows if row.kind == "sportsbook"]
    included = [book for book in books if book.included_in_consensus]
    consensus = _consensus(rows, included)
    status, home_score, away_score = _display_status(rows, tipoff, moment, schedule)
    notes = [
        "Records, form, and head-to-head use completed games whose start time is before tipoff.",
        "Basketball Reference keys are historical identifiers. They are not the official NBA game id.",
        "Outside-window and invalid quotes are listed in market movement and are not part of the consensus.",
        "The last Kalshi trade is a print. It is not an executable bid or ask.",
        "The model probability is an estimate from nba-elo-v1. It is not a market price or a betting recommendation.",
    ]
    if schedule is not None:
        notes.append("This game is listed because it is on the NBA.com games-page schedule. Market observations are optional.")
    rest = None if rest_index is None else rest_index.context_for(away_id, home_id, tipoff)
    snapshot = build_snapshot(
        rest,
        line_movement(rows),
        matchup,
        away_id=away_id,
        home_id=home_id,
        game_date=slate_date(tipoff),
    )
    return GameView(
        game=GameHeader(
            official_game_id=official_id,
            away_team_id=away_id,
            home_team_id=home_id,
            away_name=away.name,
            home_name=home.name,
            league_date=league_date,
            tipoff=tipoff.isoformat().replace("+00:00", "Z"),
            status=status,
            home_score=home_score,
            away_score=away_score,
        ),
        teams={"away": away, "home": home},
        matchup=MatchupView(
            rest_days={"away": away.rest_days, "home": home.rest_days},
            back_to_back={"away": away.back_to_back, "home": home.back_to_back},
        ),
        markets=MarketsView(
            moneylines=books,
            best_home=_best(included, "home_american"),
            best_away=_best(included, "away_american"),
            consensus=consensus,
            spreads=SpreadView(available=False, reason=SPREAD_REASON),
        ),
        kalshi=[_kalshi(row) for row in rows if row.kind == "kalshi"],
        market=market_snapshot(rows, home_id, away_id),
        history=HistoryView(
            away_recent=away.last_ten,
            home_recent=home.last_ten,
            head_to_head=meetings,
        ),
        model=_model(rows),
        notes=notes,
        matchup_snapshot=snapshot,
    )


def load_game_view(
    official_id: str,
    *,
    observation_path: Path | None = None,
    results_path: Path | None = None,
    schedule_path: Path | None = None,
    now: datetime | None = None,
) -> GameView:
    from services.nba.matchup_compute import rest_index_for
    from services.nba.matchup_store import load_matchup_inputs
    from services.nba.observation_source import load_observations
    from services.nba.slate import load_schedule, scheduled_game

    observations = load_observations(observation_path or OBSERVATION_PATH, official_id=official_id)
    results_file = results_path or RESULTS_PATH
    results = load_result_file(results_file).games if results_file.is_file() else None
    schedule = scheduled_game(official_id, schedule_path)
    games = load_schedule(schedule_path).games
    return build_game_view(
        official_id,
        observations,
        results,
        schedule=schedule,
        now=now,
        rest_index=rest_index_for(games) if games else None,
        matchup=load_matchup_inputs(),
    )


def _anchor(rows: list[ProspectiveObservation]) -> ProspectiveObservation:
    inside = [row for row in rows if row.window == "inside" and row.kind == "model"]
    if inside:
        return inside[-1]
    return rows[0]


def _with_earlier_finals(
    results: list[CompletedGame],
    observations: list[ProspectiveObservation],
    tipoff: datetime,
) -> list[CompletedGame]:
    """Add journal finals that started before tipoff and are absent from the historical file."""

    known = {(game.league_date.isoformat(), game.home_id, game.away_id) for game in results}
    added: list[CompletedGame] = []
    for row in observations:
        if row.kind != "outcome" or row.status != "final" or row.home_score is None or row.away_score is None:
            continue
        if ensure_utc(row.tipoff) >= tipoff:
            continue
        key = (row.league_date, row.home_id, row.away_id)
        if key in known:
            continue
        known.add(key)
        added.append(
            CompletedGame(
                source_key=row.official_game_id,
                identity_source="collection_outcome",
                canonical_key=f"official:{row.official_game_id}",
                season_start_year=_season_start(date.fromisoformat(row.league_date)),
                league_date=date.fromisoformat(row.league_date),
                start_time=ensure_utc(row.tipoff),
                home_id=row.home_id,
                away_id=row.away_id,
                home_name=row.home_id,
                away_name=row.away_id,
                home_score=row.home_score,
                away_score=row.away_score,
            )
        )
    return results + added


def _prior_games(
    results: list[CompletedGame],
    team_id: str,
    tipoff: datetime,
    season: int,
) -> list[CompletedGame]:
    chosen = [
        game
        for game in results
        if game.season_start_year == season
        and ensure_utc(game.start_time) < tipoff
        and team_id in {game.home_id, game.away_id}
    ]
    chosen.sort(key=lambda game: (game.start_time, game.source_key))
    return chosen


def _team_view(team_id: str, season: int, games: list[CompletedGame], league_date: str) -> TeamView:
    team = team_by_tricode(team_id)
    recent = [_recent(game, team_id) for game in games]
    last_game = games[-1] if games else None
    rest = None if last_game is None else (date.fromisoformat(league_date) - last_game.league_date).days
    return TeamView(
        team_id=team_id,
        tricode=team.tricode if team is not None else team_id.upper(),
        name=team.official_name if team is not None else team_id,
        season_start_year=season,
        record=_record(team_id, games),
        last_five=[item.result for item in reversed(recent[-5:])],
        last_ten=list(reversed(recent[-10:])),
        rest_days=rest,
        back_to_back=None if rest is None else rest == 1,
        form_available=True,
        games_counted=len(games),
    )


def _record(team_id: str, games: list[CompletedGame]) -> RecordView:
    wins = losses = scored = allowed = home_wins = home_losses = away_wins = away_losses = 0
    for game in games:
        if game.home_id == team_id:
            scored += game.home_score
            allowed += game.away_score
            if game.home_score > game.away_score:
                wins += 1
                home_wins += 1
            else:
                losses += 1
                home_losses += 1
        else:
            scored += game.away_score
            allowed += game.home_score
            if game.away_score > game.home_score:
                wins += 1
                away_wins += 1
            else:
                losses += 1
                away_losses += 1
    return RecordView(
        wins=wins,
        losses=losses,
        points_scored=scored,
        points_allowed=allowed,
        home_wins=home_wins,
        home_losses=home_losses,
        away_wins=away_wins,
        away_losses=away_losses,
    )


def _recent(game: CompletedGame, team_id: str) -> RecentGameView:
    home = game.home_id == team_id
    opponent_id = game.away_id if home else game.home_id
    opponent = team_by_tricode(opponent_id)
    scored = game.home_score if home else game.away_score
    allowed = game.away_score if home else game.home_score
    return RecentGameView(
        source_key=game.source_key,
        identity_note=(
            "Official NBA game id from the collection journal"
            if game.identity_source == "collection_outcome"
            else "Basketball Reference key, not an official NBA game id"
        ),
        league_date=game.league_date.isoformat(),
        start_time=ensure_utc(game.start_time).isoformat().replace("+00:00", "Z"),
        opponent_id=opponent_id,
        opponent_name=opponent.official_name if opponent is not None else opponent_id,
        location="home" if home else "away",
        points_scored=scored,
        points_allowed=allowed,
        result="W" if scored > allowed else "L",
    )


def _meetings(
    results: list[CompletedGame],
    home_id: str,
    away_id: str,
    tipoff: datetime,
) -> list[RecentGameView]:
    meetings = [
        game
        for game in results
        if {game.home_id, game.away_id} == {home_id, away_id} and ensure_utc(game.start_time) < tipoff
    ]
    meetings.sort(key=lambda game: game.start_time, reverse=True)
    return [_recent(game, home_id) for game in meetings]


def _book(row: ProspectiveObservation) -> BookView:
    included = (
        row.window == "inside"
        and row.status == "valid"
        and row.home_american is not None
        and row.away_american is not None
        and row.home_no_vig is not None
    )
    return BookView(
        bookmaker=row.bookmaker or "unknown",
        home_american=row.home_american,
        away_american=row.away_american,
        home_no_vig=_text(row.home_no_vig),
        away_no_vig=_text(row.away_no_vig),
        status=row.status,
        window=row.window,
        included_in_consensus=included,
        bookmaker_updated_at=_when(row.bookmaker_updated_at),
        observed_at=_when(row.observed_at) or "",
    )


def _consensus(rows: list[ProspectiveObservation], included: list[BookView]) -> ConsensusView:
    stored = [
        row
        for row in rows
        if row.kind == "consensus" and row.window == "inside" and row.status == "valid" and row.home_no_vig is not None
    ]
    names = sorted({book.bookmaker for book in included})
    if not stored or not included:
        reason = "No valid in-window moneyline consensus is stored."
        if any(row.kind == "sportsbook" and row.window != "inside" for row in rows):
            reason = "Stored moneyline quotes are outside the collection window and are excluded from consensus."
        return ConsensusView(
            available=False,
            reason=reason,
            home_probability=None,
            away_probability=None,
            book_count=0,
            bookmakers=[],
            method=CONSENSUS_METHOD,
            observed_at=None,
            bookmaker_updated_at=None,
        )
    chosen = max(stored, key=lambda row: ensure_utc(row.observed_at))
    return ConsensusView(
        available=True,
        reason=None,
        home_probability=_text(chosen.home_no_vig),
        away_probability=_text(chosen.away_no_vig),
        book_count=len(names),
        bookmakers=names,
        method=CONSENSUS_METHOD,
        observed_at=_when(chosen.observed_at),
        bookmaker_updated_at=_when(chosen.bookmaker_updated_at),
    )


def _best(books: list[BookView], field: str) -> PriceView | None:
    choice: PriceView | None = None
    for book in books:
        price = getattr(book, field)
        if not isinstance(price, int):
            continue
        if choice is None or american_to_decimal(price) > american_to_decimal(choice.american):
            choice = PriceView(bookmaker=book.bookmaker, american=price)
    return choice


def _kalshi(row: ProspectiveObservation) -> KalshiContractView:
    executable = row.window == "inside" and row.status == "valid" and row.yes_ask is not None and row.no_ask is not None
    return KalshiContractView(
        ticker=row.ticker,
        yes_team_id=row.yes_team_id,
        status=row.status,
        window=row.window,
        yes_bid=_text(row.yes_bid),
        yes_ask=_text(row.yes_ask),
        no_bid=_text(row.no_bid),
        no_ask=_text(row.no_ask),
        yes_ask_size=_text(row.yes_ask_size),
        no_ask_size=_text(row.no_ask_size),
        last_trade_yes=_text(row.last_trade_yes),
        last_trade_at=_when(row.last_trade_at),
        observed_at=_when(row.observed_at) or "",
        executable=executable,
    )


def _model(rows: list[ProspectiveObservation]) -> ModelView:
    models = [row for row in rows if row.kind == "model" and row.home_probability is not None]
    inside = [row for row in models if row.window == "inside" and row.status == "valid"]
    chosen = inside[-1] if inside else (models[-1] if models else None)
    if chosen is None:
        return ModelView(
            available=False,
            version=None,
            home_probability=None,
            away_probability=None,
            generated_at=None,
            observed_at=None,
            window=None,
            status=None,
            label="No model estimate is stored. This is not a market price.",
        )
    label = "Model estimate from nba-elo-v1. Separate from the sportsbook consensus and from Kalshi."
    if chosen.window != "inside" or chosen.status != "valid":
        label = "Model estimate stored outside the collection window. It is not an in-window comparison."
    return ModelView(
        available=True,
        version=chosen.model_version,
        home_probability=_text(chosen.home_probability),
        away_probability=_text(chosen.away_probability),
        generated_at=_when(chosen.predicted_at),
        observed_at=_when(chosen.observed_at),
        window=chosen.window,
        status=chosen.status,
        label=label,
    )


def movement_points(view: GameView) -> list[MovementView]:
    """Chronological stored observations. None are labeled opening or closing."""

    points: list[MovementView] = []
    for book in view.markets.moneylines:
        points.append(
            MovementView(
                observed_at=book.observed_at,
                source_at=book.bookmaker_updated_at,
                kind="sportsbook",
                window=book.window,
                status=book.status,
                label=book.bookmaker,
                classification=_class(book.window, book.status),
                home_american=book.home_american,
                away_american=book.away_american,
                home_no_vig=book.home_no_vig,
            )
        )
    for contract in view.kalshi:
        points.append(
            MovementView(
                observed_at=contract.observed_at,
                source_at=contract.last_trade_at,
                kind="kalshi",
                window=contract.window,
                status=contract.status,
                label=contract.ticker or "kalshi",
                classification=_class(contract.window, contract.status),
                yes_ask=contract.yes_ask,
                last_trade_yes=contract.last_trade_yes,
            )
        )
    consensus = view.markets.consensus
    if consensus.available and consensus.observed_at is not None:
        points.append(
            MovementView(
                observed_at=consensus.observed_at,
                source_at=consensus.bookmaker_updated_at,
                kind="consensus",
                window="inside",
                status="valid",
                label="sportsbook consensus",
                classification="in_window",
                home_no_vig=consensus.home_probability,
            )
        )
    if view.model.available and view.model.observed_at is not None:
        points.append(
            MovementView(
                observed_at=view.model.observed_at,
                source_at=view.model.generated_at,
                kind="model",
                window=view.model.window or "",
                status=view.model.status or "",
                label=view.model.version or "model",
                classification=_class(view.model.window or "", view.model.status or ""),
                home_no_vig=view.model.home_probability,
            )
        )
    points.sort(key=lambda point: point.observed_at)
    return points


def _class(window: str, status: str) -> str:
    if window == "inside" and status == "valid":
        return "in_window"
    if window == "inside":
        return "in_window_invalid"
    if window == "before_window":
        return "outside_window"
    return window or status


def _unavailable_team(team_id: str, season: int) -> TeamView:
    team = team_by_tricode(team_id)
    return TeamView(
        team_id=team_id,
        tricode=team.tricode if team is not None else team_id.upper(),
        name=team.official_name if team is not None else team_id,
        season_start_year=season,
        form_available=False,
    )


def market_snapshot(
    rows: list[ProspectiveObservation],
    home_id: str,
    away_id: str,
    fee_multiplier: Decimal | None = None,
) -> MarketSnapshot:
    """Consensus and Kalshi asks from valid in-window rows only, with the estimated fee beside each ask."""

    if fee_multiplier is None:
        from config import settings

        fee_multiplier = settings.kalshi_fee_multiplier
    return _with_fees(_market_snapshot(rows, home_id, away_id), fee_multiplier)


def _with_fees(snapshot: MarketSnapshot, multiplier: Decimal) -> MarketSnapshot:
    fees = {
        "kalshi_home_fee": fee_text(snapshot.kalshi_home_ask, multiplier),
        "kalshi_away_fee": fee_text(snapshot.kalshi_away_ask, multiplier),
        "latest_kalshi_home_fee": fee_text(snapshot.latest_kalshi_home_ask, multiplier),
        "latest_kalshi_away_fee": fee_text(snapshot.latest_kalshi_away_ask, multiplier),
    }
    if all(value is None for value in fees.values()):
        return snapshot
    return snapshot.model_copy(
        update={
            **fees,
            "kalshi_fee_multiplier": format(multiplier.normalize(), "f"),
            "kalshi_fee_contracts": 1,
            "kalshi_fee_basis": KALSHI_FEE_BASIS,
        }
    )


def _market_snapshot(rows: list[ProspectiveObservation], home_id: str, away_id: str) -> MarketSnapshot:

    books = [_book(row) for row in rows if row.kind == "sportsbook"]
    included = [book for book in books if book.included_in_consensus]
    consensus = _consensus(rows, included)
    home_ask, away_ask, kalshi_at = _executable_asks(rows, home_id, away_id)
    if consensus.available:
        return MarketSnapshot(
            freshness="in_window",
            observed_at=consensus.observed_at,
            consensus_home=consensus.home_probability,
            consensus_away=consensus.away_probability,
            book_count=consensus.book_count,
            kalshi_home_ask=home_ask,
            kalshi_away_ask=away_ask,
            kalshi_observed_at=kalshi_at,
        )
    market_rows = [row for row in rows if row.kind in {"sportsbook", "kalshi", "consensus"}]
    if market_rows:
        latest = max(market_rows, key=lambda row: ensure_utc(row.observed_at))
        outside = _outside_quote(rows, home_id, away_id)
        return MarketSnapshot(
            freshness="outside_window",
            observed_at=_when(latest.observed_at),
            latest_home=None if outside is None else outside.home,
            latest_away=None if outside is None else outside.away,
            latest_observed_at=None if outside is None else outside.observed_at,
            latest_window=None if outside is None else outside.window,
            latest_book_count=0 if outside is None else outside.book_count,
            latest_kalshi_home_ask=None if outside is None else outside.kalshi_home_ask,
            latest_kalshi_away_ask=None if outside is None else outside.kalshi_away_ask,
            latest_kalshi_observed_at=None if outside is None else outside.kalshi_observed_at,
        )
    return MarketSnapshot(freshness="unavailable", observed_at=None)


@dataclass(frozen=True)
class _OutsideQuote:
    home: str | None
    away: str | None
    observed_at: str | None
    window: str | None
    book_count: int
    kalshi_home_ask: str | None
    kalshi_away_ask: str | None
    kalshi_observed_at: str | None


def _outside_quote(rows: list[ProspectiveObservation], home_id: str, away_id: str) -> _OutsideQuote | None:
    """Newest priced snapshot whose window is not the pregame collection window.

    Consensus and Kalshi are each taken from their own newest observation and carry their own timestamps, so a
    reader can tell whether they describe the same moment. A Kalshi row counts only when it has both a YES and a
    NO ask (the in-window executable rule) and names the home or the away team. Last-trade prices are never used.
    """

    consensus_rows = [
        row
        for row in rows
        if row.kind == "consensus" and row.window != "inside" and row.home_no_vig is not None
    ]
    chosen = max(consensus_rows, key=lambda row: ensure_utc(row.observed_at)) if consensus_rows else None
    book_count = 0
    if chosen is not None:
        book_count = sum(
            1
            for row in rows
            if row.kind == "sportsbook"
            and row.window != "inside"
            and row.observed_at == chosen.observed_at
            and row.home_american is not None
        )
    home_ask = away_ask = kalshi_at = None
    kalshi_rows = [
        row
        for row in rows
        if row.kind == "kalshi"
        and row.window != "inside"
        and row.yes_ask is not None
        and row.no_ask is not None
        and row.yes_team_id in {home_id, away_id}
    ]
    if kalshi_rows:
        stamp = max(ensure_utc(row.observed_at) for row in kalshi_rows)
        for row in kalshi_rows:
            if ensure_utc(row.observed_at) != stamp:
                continue
            contract = _kalshi(row)
            kalshi_at = contract.observed_at
            if contract.yes_team_id == home_id:
                home_ask = contract.yes_ask
            else:
                away_ask = contract.yes_ask
    if chosen is None and home_ask is None and away_ask is None:
        return None
    return _OutsideQuote(
        home=None if chosen is None else _text(chosen.home_no_vig),
        away=None if chosen is None else _text(chosen.away_no_vig),
        observed_at=None if chosen is None else _when(chosen.observed_at),
        window=None if chosen is None else chosen.window,
        book_count=book_count,
        kalshi_home_ask=home_ask,
        kalshi_away_ask=away_ask,
        kalshi_observed_at=kalshi_at,
    )


def _executable_asks(
    rows: list[ProspectiveObservation],
    home_id: str,
    away_id: str,
) -> tuple[str | None, str | None, str | None]:
    home_ask = away_ask = observed = None
    for row in rows:
        if row.kind != "kalshi":
            continue
        contract = _kalshi(row)
        if not contract.executable or contract.yes_team_id not in {home_id, away_id}:
            continue
        if contract.yes_team_id == home_id:
            home_ask = contract.yes_ask
        else:
            away_ask = contract.yes_ask
        observed = contract.observed_at
    return home_ask, away_ask, observed


def _display_status(
    rows: list[ProspectiveObservation],
    tipoff: datetime,
    now: datetime,
    schedule: ScheduleGame | None,
) -> tuple[str, int | None, int | None]:
    outcome = next(
        (row for row in rows if row.kind == "outcome" and row.status in {"final", "postponed", "canceled", "suspended"}),
        None,
    )
    if outcome is not None:
        if outcome.status == "final":
            return outcome.status, outcome.home_score, outcome.away_score
        return outcome.status, None, None
    if schedule is not None:
        if schedule.status in {"final", "live"}:
            return schedule.status, schedule.home_score, schedule.away_score
        return schedule.status, None, None
    return _status(rows, tipoff, now), None, None


def _status(rows: list[ProspectiveObservation], tipoff: datetime, now: datetime) -> str:
    outcome = next((row for row in rows if row.kind == "outcome"), None)
    if outcome is not None and outcome.status in {"final", "postponed", "canceled", "suspended"}:
        return outcome.status
    if now < tipoff:
        return "upcoming"
    return "final_unavailable"


def _season_start(league_date: date) -> int:
    return league_date.year if league_date.month >= 8 else league_date.year - 1


def _text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value, "f")


def _when(value: datetime | None) -> str | None:
    if value is None:
        return None
    return ensure_utc(value).isoformat().replace("+00:00", "Z")
