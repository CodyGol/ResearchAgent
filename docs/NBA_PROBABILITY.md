# NBA independent probability

Phase 2.5 replaces the champion decision below with a training, validation, and untouched 2026-27 test split. Read `docs/NBA_VALIDATION.md` for that result. The table in this file remains the earlier mixed holdout.

The win probability does not use sportsbook odds or Kalshi prices. A finished game updates ratings only after its pregame probability is stored. Predictions are insert-only in `nba_predictions` (migration 006). A new model version is a new row.

## Data that exists

`data/nba/bref_completed_games.json` was parsed from the basketball-reference schedule pages listed in that file, retrieved at `2026-12-03T18:34:06Z`. It contains 1,644 completed games from 2025-10-21 through 2026-12-02: the 2025-26 regular season and postseason, plus 2026-27 games that already had scores. Rows without a score were skipped. The identity is the basketball-reference box-score key, for example `bref:202510210OKC`. That key is not the official 10-digit NBA game id and is not joined to sportsbook or Kalshi rows.

`finals_from_league_schedule` reads official game ids when a league schedule document includes final scores. The public schedule CDN returned HTTP 403 from this environment, so no official-id history file was stored.

## Features that are calculated

Version `nba-features-v1`, from information before tipoff:

- Elo difference, with home court applied in the Elo probability and not again as a separate logistic column.
- Rest difference, back-to-back flags, and games played in the prior seven days.
- Recent margin, shrunk toward zero.
- Travel as the distance between home cities of the previous site and the current site.

The first game for a team leaves rest and travel unknown. Those rows are zero in the logistic vector and named in `limitations`. Adjusted offensive rating, defensive rating, net rating, pace, effective field-goal percentage, turnover rate, rebounding rate, and free-throw rate are not calculated. The source has no box scores.

`PlayerAvailability` accepts `missing`, `validated`, or `uncertain`. Missing and uncertain are recorded. Neither status changes the probability. No player impact is estimated.

## Walk-forward result

Training uses only games that already finished. Platt calibration is fit on the earlier half of scored logistic predictions and applied to the later half. The constant baseline is the earlier home-win rate. No random split is used. On this extract the later slice has 745 games.

| Model | Brier | Log loss |
| --- | ---: | ---: |
| Elo `nba-elo-v1` | 0.2037 | 0.5949 |
| Logistic `nba-logit-v1` | 0.2077 | 0.6033 |
| Calibrated logistic | 0.2229 | 0.6380 |
| Constant home-win rate | 0.2476 | 0.6883 |

Elo has the lower Brier score and the lower log loss, and it also beats the constant baseline. The extra matchup features and the calibration layer did not improve this sample. That is the measured result, not a claim that Elo is calibrated in every bucket.

Elo home-win probability versus the observed home-win rate on the same 745 games:

| Predicted bucket | Games | Mean predicted | Observed |
| --- | ---: | ---: | ---: |
| 0.2–0.3 | 37 | 0.258 | 0.216 |
| 0.3–0.4 | 69 | 0.353 | 0.130 |
| 0.4–0.5 | 79 | 0.454 | 0.304 |
| 0.5–0.6 | 106 | 0.552 | 0.519 |
| 0.6–0.7 | 133 | 0.650 | 0.617 |
| 0.7–0.8 | 169 | 0.748 | 0.686 |
| 0.8–0.9 | 123 | 0.843 | 0.813 |
| 0.9–1.0 | 24 | 0.917 | 0.917 |

The 0.3–0.4 and 0.4–0.5 buckets are not reliable. Home underdogs won less often than those probabilities said. Postseason games stay in the 2025 rating path. They are not a separate season. By season on this same slice, 2025 Elo Brier is 0.1824 (423 games, mean predicted 0.635, observed 0.591) and 2026 Elo Brier is 0.2317 (322 games, mean predicted 0.619, observed 0.516). The partial 2026-27 season is the weaker slice.

`scripts/evaluate_nba_probability.py` reprints the full report from the extract.

## Upcoming games

`predict_upcoming` rates a game that is not in the history. It abstains when either team has fewer than 10 prior games in that history, and it refuses history that does not end before tipoff. Abstentions are stored with null probabilities and status `abstained`.
