# NBA market comparison

Champion remains `nba-elo-v1`. The locked 2026-27 test was not recomputed. No home-court change was promoted.

## Home-court study

Settings were scored on the validation portion of 2025-26 only. A setting is promoted only after a later forward window that is not the locked test. That window does not exist yet.

Equal-strength home probability at 100 Elo points: 0.6401.
Training mean probability 0.631, observed 0.538.

| Version | Home points | Games | Brier | Log loss | Mean probability | Observed | Beats baseline | Promoted |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| nba-elo-home0-experiment | 0 | 529 | 0.1919 | 0.5681 | 0.507 | 0.565 | False | False |
| nba-elo-home50-experiment | 50 | 529 | 0.1877 | 0.5593 | 0.571 | 0.565 | True | False |
| nba-elo-home75-experiment | 75 | 529 | 0.1889 | 0.5615 | 0.603 | 0.565 | True | False |
| nba-elo-v1 | 100 | 529 | 0.1921 | 0.5679 | 0.633 | 0.565 | False | False |
| nba-elo-home150-experiment | 150 | 529 | 0.2036 | 0.5926 | 0.689 | 0.565 | False | False |

Rating difference is home rating minus away rating, before the home-court term is added.

| Band | Games | Mean rating difference | Mean probability | Observed |
| --- | ---: | ---: | ---: | ---: |
| below -150 | 65 | -229.1 | 0.327 | 0.062 |
| -150 to -50 | 121 | -93.9 | 0.509 | 0.372 |
| -50 to 50 | 138 | 1.7 | 0.641 | 0.616 |
| 50 to 150 | 122 | 96.0 | 0.754 | 0.754 |
| above 150 | 83 | 223.6 | 0.861 | 0.880 |

Teams with at least 8 validation home games: 30. Overpredicted: 22. Underpredicted: 8.

Findings:

- On validation, nba-elo-v1 mean home probability is 0.633 and the observed home-win rate is 0.565.
- The locked 2026-27 test was not scored and no home-court setting was promoted.
- Equal ratings convert to 0.640 because the home term is 100 points on a 400-point scale.
- These validation-only settings beat nba-elo-v1 on both scores and stay unpromoted because the only later window is the locked test: nba-elo-home50-experiment, nba-elo-home75-experiment.
- 22 of 30 teams with at least 8 validation home games were overpredicted.
- Games with a rating difference between -50 and 50: mean probability 0.641, observed 0.616, 138 games.
- The validation probability gap is 0.068. It is not treated as a constant to subtract from future predictions.

## Historical sportsbook prices

No historical NBA moneyline was downloaded. The comparison file contains zero records.

Mapped games that could receive an official id: 1191. Unmapped games excluded: 453.
Distinct 5-minute tip buckets among mapped games: 766.
Documented cost for one US h2h snapshot is 10 credits, so that bucket count is about 7660 credits. Provider called: False.

Request shape, without a key: `/v4/historical/sports/basketball_nba/odds?regions=us&markets=h2h&oddsFormat=american&date=2025-10-21T23:00:00Z`.

- The current NBA odds client requests /v4/sports/basketball_nba/odds. It does not request historical snapshots.
- The v4 guide describes GET /v4/historical/sports/{sport}/odds on paid plans, from 2020-06-06, at 10 credits for one region and one market.
- That guide says the returned snapshot is the closest one at or before the requested timestamp.
- 1191 mapped games have official ids and fall inside that documented archive window. 453 unmapped games are excluded.
- One h2h snapshot per distinct 5-minute tip bucket would be 766 requests and about 7660 credits. No request was sent.
- Stored NBA moneylines usable for this comparison: 0. Comparable games: 0.
- The earlier 2026-05-13 archive date in the project notes describes the other odds host, not api.the-odds-api.com.

A stored comparison requires the official game id, a prediction timestamp before tipoff, `nba-elo-v1` home and away probabilities, both moneyline sides, a capture time at or before that prediction, the bookmaker, the proportional no-vig price, and the source. The consensus is the mean of those no-vig home probabilities. The best price is the highest decimal odds on the home side. Closing prices after the prediction cutoff are rejected.

Evaluation status: `not_measured`. Games: 0. Elo incremental value is not measured.

## Disagreement and Kalshi

There are no model-minus-market segments because there are no comparable games. Outcome frequency would not be a profit even if those segments existed.

A Kalshi entry needs an executable ask, the size at that ask, a fee, and a slippage amount, plus the independent probability if expected value is required. Those fee and slippage values are not in the order-book snapshot. No order is produced.
