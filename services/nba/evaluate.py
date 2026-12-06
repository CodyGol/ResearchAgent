"""Chronological walk-forward evaluation. Later games never train an earlier prediction."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from services.nba.availability import PlayerAvailability, availability_limitation
from services.nba.elo import (
    ELO_VERSION,
    EloState,
    begin_season,
    home_win_probability,
    snapshot,
    update_ratings,
)
from services.nba.features import DATA_GAPS, FEATURE_NAMES, FEATURE_VERSION, TeamHistory, feature_row, record_result, vector
from services.nba.logistic import (
    CALIBRATED_VERSION,
    LOGIT_VERSION,
    apply_platt,
    fit_logistic,
    fit_platt,
    predict_probability,
)
from services.nba.predictions import (
    IndependentPrediction,
    MemoryPredictionStore,
    abstained_prediction,
    issued_prediction,
)
from services.nba.results import CompletedGame
from services.sports.scoring import binary_brier_score, binary_log_loss

MIN_TEAM_GAMES = 10
CLAIM_MIN_GAMES = 200


class ScoredPrediction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str
    season_start_year: int
    home_won: bool
    home_probability: Decimal
    home_was_favorite: bool


class ModelScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str
    games: int
    brier: Decimal | None
    log_loss: Decimal | None


class SliceScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str
    slice_name: str
    games: int
    brier: Decimal | None
    mean_predicted: Decimal | None = None
    observed_rate: Decimal | None = None


class EvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    held_out_games: int
    scores: list[ModelScore] = Field(default_factory=list)
    slices: list[SliceScore] = Field(default_factory=list)
    preferred_model: str | None = None
    limitations: list[str] = Field(default_factory=list)
    data_gaps: list[str] = Field(default_factory=lambda: list(DATA_GAPS))


@dataclass
class WalkForward:
    predictions: list[IndependentPrediction] = field(default_factory=list)
    scored: list[ScoredPrediction] = field(default_factory=list)
    store: MemoryPredictionStore = field(default_factory=MemoryPredictionStore)


def walk_forward(
    games: list[CompletedGame],
    *,
    store: MemoryPredictionStore | None = None,
    block_size: int = 1,
    fit_steps: int = 80,
    availability: PlayerAvailability | None = None,
) -> WalkForward:
    """Fit only on games that have already finished. Record the prediction, then apply the result."""

    ordered = sorted(games, key=lambda game: (game.start_time, game.source_key))
    state = EloState()
    histories: dict[str, TeamHistory] = {}
    memory = store or MemoryPredictionStore()
    result = WalkForward(store=memory)
    weights: list[float] | None = None
    trained_through = 0
    prior_rows: list[list[float]] = []
    prior_outcomes: list[int] = []
    for index, game in enumerate(ordered):
        state = begin_season(state, game.season_start_year)
        cutoff = ordered[index - 1].start_time if index else None
        row = feature_row(
            game.home_id,
            game.away_id,
            game.league_date,
            state,
            histories,
            data_cutoff=None if cutoff is None else cutoff.isoformat(),
        )
        issued_at = game.start_time - timedelta(seconds=1)
        limitation = availability_limitation(availability)
        limitations = list(row.limitations)
        if limitation is not None:
            limitations.append(limitation)
        home_games = state.games_played.get(game.home_id, 0)
        away_games = state.games_played.get(game.away_id, 0)
        thin = home_games < MIN_TEAM_GAMES or away_games < MIN_TEAM_GAMES
        elo_probability = home_win_probability(state, game.home_id, game.away_id)
        _store_model(
            result,
            game,
            model_id="elo",
            model_version=ELO_VERSION,
            issued_at=issued_at,
            cutoff=cutoff,
            probability=None if thin else elo_probability,
            uncertainty="thin_history" if thin else "elo_closed_form",
            limitations=limitations + (["thin_history"] if thin else []),
            snapshot=_snapshot(row, state, game),
        )
        if index >= block_size and index % block_size == 0 and prior_rows:
            weights = fit_logistic(prior_rows, prior_outcomes, steps=fit_steps)
            trained_through = index
        usable_weights = weights if weights is not None and trained_through <= index else None
        if usable_weights is None or thin:
            _store_model(
                result,
                game,
                model_id="logistic",
                model_version=LOGIT_VERSION,
                issued_at=issued_at,
                cutoff=cutoff,
                probability=None,
                uncertainty="not_yet_trained" if usable_weights is None else "thin_history",
                limitations=limitations + ["independent_of_market_prices"],
                snapshot=_snapshot(row, state, game),
            )
        else:
            probability = Decimal(str(predict_probability(usable_weights, vector(row)))).quantize(Decimal("0.00000001"))
            _store_model(
                result,
                game,
                model_id="logistic",
                model_version=LOGIT_VERSION,
                issued_at=issued_at,
                cutoff=cutoff,
                probability=probability,
                uncertainty="walk_forward_block",
                limitations=limitations + ["independent_of_market_prices"],
                snapshot=_snapshot(row, state, game),
            )
            result.scored.append(
                ScoredPrediction(
                    model_id="logistic",
                    season_start_year=game.season_start_year,
                    home_won=game.home_won,
                    home_probability=probability,
                    home_was_favorite=probability >= Decimal("0.5"),
                )
            )
        if not thin:
            result.scored.append(
                ScoredPrediction(
                    model_id="elo",
                    season_start_year=game.season_start_year,
                    home_won=game.home_won,
                    home_probability=elo_probability,
                    home_was_favorite=elo_probability >= Decimal("0.5"),
                )
            )
        prior_rows.append(vector(row))
        prior_outcomes.append(1 if game.home_won else 0)
        for team_id in (game.home_id, game.away_id):
            current = snapshot(state, team_id)
            memory.insert_rating(
                {
                    "team_id": team_id,
                    "as_of_game_id": game.canonical_key,
                    "model_version": ELO_VERSION,
                    "rating": format(current.rating, "f"),
                    "games_played": current.games_played,
                    "season_start_year": game.season_start_year,
                    "recorded_at": game.start_time.isoformat(),
                }
            )
        state = update_ratings(state, game.home_id, game.away_id, home_won=game.home_won)
        record_result(histories, game)
    return result


def evaluate_models(
    games: list[CompletedGame],
    *,
    claim_min_games: int = CLAIM_MIN_GAMES,
    block_size: int = 100,
    fit_steps: int = 200,
) -> EvaluationReport:
    """Score Elo, logistic regression, and Platt calibration on a later time slice."""

    walked = walk_forward(games, block_size=block_size, fit_steps=fit_steps)
    by_model: dict[str, list[ScoredPrediction]] = defaultdict(list)
    for item in walked.scored:
        by_model[item.model_id].append(item)
    logistic = by_model.get("logistic", [])
    elo = by_model.get("elo", [])
    if len(logistic) < 8 or len(elo) < 8:
        return EvaluationReport(
            status="insufficient_evidence",
            held_out_games=0,
            limitations=["Fewer than 8 scored predictions. No model is preferred."],
        )
    split = len(logistic) // 2
    platt_a, platt_b = fit_platt(
        [float(item.home_probability) for item in logistic[:split]],
        [1 if item.home_won else 0 for item in logistic[:split]],
    )
    calibrated: list[ScoredPrediction] = []
    for item in logistic[split:]:
        probability = Decimal(str(apply_platt(platt_a, platt_b, float(item.home_probability)))).quantize(Decimal("0.00000001"))
        calibrated.append(item.model_copy(update={"model_id": "logistic_calibrated", "home_probability": probability, "home_was_favorite": probability >= Decimal("0.5")}))
    elo_tail = _align_tail(elo, logistic[split:])
    tail = logistic[split:]
    train = logistic[:split]
    home_rate = (Decimal(sum(1 for item in train if item.home_won) + 1) / Decimal(len(train) + 2)).quantize(Decimal("0.00000001"))
    baseline = [
        item.model_copy(
            update={
                "model_id": "constant_home_rate",
                "home_probability": home_rate,
                "home_was_favorite": home_rate >= Decimal("0.5"),
            }
        )
        for item in tail
    ]
    compared = {
        "elo": elo_tail,
        "logistic": tail,
        "logistic_calibrated": calibrated,
        "constant_home_rate": baseline,
    }
    scores = [_score(model_id, rows) for model_id, rows in compared.items()]
    slices: list[SliceScore] = []
    for model_id, rows in compared.items():
        slices.extend(_slices(model_id, rows))
    held_out = len(logistic) - split
    preferred = None
    limitations = [
        "Calibration coefficients are fit on the earlier half of the scored logistic predictions and applied only to the later half.",
        "Market prices are not model inputs.",
        "The constant home-win rate is fit on the earlier scored games and applied unchanged to the later games.",
        "Travel distance is the home-city separation between the previous site and the current site, not a measured itinerary.",
        "Scores are home-win probabilities. The away probability is one minus the home probability.",
    ]
    preferred = None
    if held_out < claim_min_games:
        limitations.append(
            f"Held-out sample is {held_out} games, below {claim_min_games}. The scores are descriptive and no model is preferred."
        )
        status = "insufficient_evidence"
    else:
        status = "evaluated"
        preferred = _prefer([score for score in scores if score.model_id != "constant_home_rate"])
        baseline_score = next(score for score in scores if score.model_id == "constant_home_rate")
        winner = next((score for score in scores if score.model_id == preferred), None)
        if preferred is None:
            limitations.append("No model has both a lower Brier score and a lower log loss than the others.")
        elif winner is None or not (winner.brier < baseline_score.brier and winner.log_loss < baseline_score.log_loss):
            preferred = None
            limitations.append("The leading model did not beat the constant home-win-rate baseline on both scores.")
        drifted = [
            item
            for item in slices
            if item.slice_name.startswith("home_probability")
            and item.mean_predicted is not None
            and item.observed_rate is not None
            and abs(item.mean_predicted - item.observed_rate) > Decimal("0.10")
        ]
        if drifted:
            limitations.append(
                "At least one probability bucket differs from the observed home-win rate by more than 0.10. A lower Brier score does not make every bucket reliable."
            )
    return EvaluationReport(
        status=status,
        held_out_games=held_out,
        scores=scores,
        slices=slices,
        preferred_model=preferred,
        limitations=limitations,
    )


def predict_upcoming(
    history: list[CompletedGame],
    *,
    canonical_game_id: str,
    home_id: str,
    away_id: str,
    league_date: date,
    start_time: datetime,
    predicted_at: datetime,
    availability: PlayerAvailability | None = None,
) -> list[IndependentPrediction]:
    """Probabilities for a game that has not been played. History must already be finished."""

    if any(game.start_time >= start_time for game in history):
        raise ValueError("history contains a game that does not precede this tip")
    ordered = sorted(history, key=lambda item: (item.start_time, item.source_key))
    state = EloState()
    histories: dict[str, TeamHistory] = {}
    prior_rows: list[list[float]] = []
    prior_outcomes: list[int] = []
    for game in ordered:
        state = begin_season(state, game.season_start_year)
        prior_rows.append(
            vector(
                feature_row(
                    game.home_id,
                    game.away_id,
                    game.league_date,
                    state,
                    histories,
                    data_cutoff=None,
                )
            )
        )
        prior_outcomes.append(1 if game.home_won else 0)
        state = update_ratings(state, game.home_id, game.away_id, home_won=game.home_won)
        record_result(histories, game)
    cutoff = ordered[-1].start_time if ordered else None
    row = feature_row(home_id, away_id, league_date, state, histories, data_cutoff=None if cutoff is None else cutoff.isoformat())
    limitations = list(row.limitations)
    extra = availability_limitation(availability)
    if extra is not None:
        limitations.append(extra)
    thin = state.games_played.get(home_id, 0) < MIN_TEAM_GAMES or state.games_played.get(away_id, 0) < MIN_TEAM_GAMES
    elo_probability = None if thin else home_win_probability(state, home_id, away_id)
    snapshot_body = row.model_dump(mode="json")
    snapshot_body["market_inputs"] = []
    predictions = [
        _one(
            canonical_game_id,
            "elo",
            ELO_VERSION,
            predicted_at,
            cutoff,
            elo_probability,
            "thin_history" if thin else "elo_closed_form",
            limitations + (["thin_history"] if thin else []),
            snapshot_body,
        )
    ]
    logistic_probability = None
    if not thin and len(prior_rows) >= 8:
        weights = fit_logistic(prior_rows, prior_outcomes, steps=80)
        logistic_probability = Decimal(str(predict_probability(weights, vector(row)))).quantize(Decimal("0.00000001"))
    predictions.append(
        _one(
            canonical_game_id,
            "logistic",
            LOGIT_VERSION,
            predicted_at,
            cutoff,
            logistic_probability,
            "thin_history" if thin else "not_yet_trained" if logistic_probability is None else "fit_on_prior_games",
            limitations + ["independent_of_market_prices"],
            snapshot_body,
        )
    )
    return predictions


def _one(
    canonical_game_id: str,
    model_id: str,
    model_version: str,
    predicted_at: datetime,
    cutoff: datetime | None,
    probability: Decimal | None,
    uncertainty: str,
    limitations: list[str],
    snapshot_body: dict[str, object],
) -> IndependentPrediction:
    if probability is None:
        return abstained_prediction(
            canonical_game_id=canonical_game_id,
            predicted_at=predicted_at,
            model_id=model_id,
            model_version=model_version,
            feature_version=FEATURE_VERSION,
            data_cutoff=cutoff,
            uncertainty=uncertainty,
            limitations=limitations,
            feature_snapshot=snapshot_body,
        )
    return issued_prediction(
        canonical_game_id=canonical_game_id,
        predicted_at=predicted_at,
        model_id=model_id,
        model_version=model_version,
        feature_version=FEATURE_VERSION,
        data_cutoff=cutoff,
        home_win_probability=probability,
        uncertainty=uncertainty,
        limitations=limitations,
        feature_snapshot=snapshot_body,
    )


def _store_model(
    result: WalkForward,
    game: CompletedGame,
    *,
    model_id: str,
    model_version: str,
    issued_at: datetime,
    cutoff: datetime | None,
    probability: Decimal | None,
    uncertainty: str,
    limitations: list[str],
    snapshot: dict[str, object],
) -> None:
    prediction = _one(
        game.canonical_key,
        model_id,
        model_version,
        issued_at,
        cutoff,
        probability,
        uncertainty,
        limitations,
        snapshot,
    )
    result.store.insert(prediction)
    result.predictions.append(prediction)


def _snapshot(row: object, state: EloState, game: CompletedGame) -> dict[str, object]:
    body = row.model_dump(mode="json")
    body["feature_names"] = list(FEATURE_NAMES)
    body["home_rating"] = format(snapshot_rating(state, game.home_id), "f")
    body["away_rating"] = format(snapshot_rating(state, game.away_id), "f")
    body["market_inputs"] = []
    return body


def snapshot_rating(state: EloState, team_id: str):
    return snapshot(state, team_id).rating


def _align_tail(elo_rows: list[ScoredPrediction], logistic_tail: list[ScoredPrediction]) -> list[ScoredPrediction]:
    """Elo is scored on every eligible game. Logistic starts later, so the shared tail is the end."""

    return elo_rows[-len(logistic_tail) :]


def _score(model_id: str, rows: list[ScoredPrediction]) -> ModelScore:
    if not rows:
        return ModelScore(model_id=model_id, games=0, brier=None, log_loss=None)
    brier = sum(
        (binary_brier_score(item.home_probability, 1 if item.home_won else 0) for item in rows),
        Decimal(0),
    ) / Decimal(len(rows))
    loss = sum(
        (binary_log_loss(item.home_probability, 1 if item.home_won else 0) for item in rows),
        Decimal(0),
    ) / Decimal(len(rows))
    return ModelScore(model_id=model_id, games=len(rows), brier=brier, log_loss=loss)


def _slices(model_id: str, rows: list[ScoredPrediction]) -> list[SliceScore]:
    groups: dict[str, list[ScoredPrediction]] = defaultdict(list)
    for item in rows:
        groups[f"season:{item.season_start_year}"].append(item)
        groups["home_favorite" if item.home_was_favorite else "home_underdog"].append(item)
        groups[_bucket(item.home_probability)].append(item)
    slices: list[SliceScore] = []
    for name, grouped in sorted(groups.items()):
        if len(grouped) < 20:
            continue
        scored = _score(model_id, grouped)
        mean_predicted = sum((item.home_probability for item in grouped), Decimal(0)) / Decimal(len(grouped))
        observed = Decimal(sum(1 for item in grouped if item.home_won)) / Decimal(len(grouped))
        slices.append(
            SliceScore(
                model_id=model_id,
                slice_name=name,
                games=scored.games,
                brier=scored.brier,
                mean_predicted=mean_predicted,
                observed_rate=observed,
            )
        )
    return slices


def _bucket(probability: Decimal) -> str:
    lower = int(probability * 10) / 10
    upper = lower + 0.1
    return f"home_probability:{lower:.1f}-{upper:.1f}"


def _prefer(scores: list[ModelScore]) -> str | None:
    ranked = [score for score in scores if score.brier is not None and score.log_loss is not None and score.games > 0]
    if len(ranked) < 2:
        return None
    best = min(ranked, key=lambda score: (score.brier, score.log_loss))
    others = [score for score in ranked if score.model_id != best.model_id]
    if all(best.brier < score.brier and best.log_loss < score.log_loss for score in others):
        return best.model_id
    return None
