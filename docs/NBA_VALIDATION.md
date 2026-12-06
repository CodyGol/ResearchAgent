# NBA validation

This report is produced by `scripts/validate_nba_model.py` from the recorded game files. It does not call a provider.

Champion: `nba-elo-v1`. Production constants remain `nba-elo-v1`.
The validation choice did not improve both scores on the untouched 2026-27 test. Raw Elo stays the champion.

## Identity

Basketball-reference keys join to official NBA game ids only when the home team, the away team, and the league date agree, and the official game code repeats those three fields. Team names are not a join key. The UTC date is not a join key. A postponed official row is not a candidate. Two official rows for the same teams and league date map nothing.

Source: `https://data.nba.com/data/10s/v2015/json/mobile_teams/nba/2025/league/00_full_schedule.json`. Retrieved `2026-12-03T19:13:27+00:00`.
The public schedule CDN returned HTTP 403. `stats.nba.com` scheduleleaguev2 returned no bytes before the timeout. The 2026-27 mobile schedule URL returned HTTP 403. The 2025-26 mobile schedule is the official-id source that responded. Its regular-season status codes were still `1` (scheduled), including games that had already been played, so this crosswalk is not a score confirmation.

| | Games |
| --- | ---: |
| Historical games | 1644 |
| Mapped | 1191 |
| Unmapped | 453 |
| Ambiguous | 0 |
| Rejected official rows | 6 |
| Postponed official rows excluded | 0 |

Field agreement on mapped rows is 1191 of 1191. That checks home, away, league date, and game code. It does not check scores.
Mapped rows whose source status is not final: 1191.
Mapped rows whose official UTC date differs from the league date: 919. Joining those league dates to the UTC date field would miss 919.

Unmapped reasons:

- `outside_official_coverage`: 413
- `team_date_not_listed`: 40

Historical games by season, then mapped games by season:

- 2025: 1322 historical, 1191 mapped
- 2026: 322 historical, 0 mapped

Rejected official rows:

- `unknown_team`: 6

Rejected rows use tricodes outside the 30-team registry. They are not assigned an NBA team by name.

## Elo periods

Training is the first 60 percent of the 2025-26 season. Validation is the rest of that season, including the games after the regular-season schedule file ends. The 2026-27 games are the untouched test. No Elo setting and no calibration coefficient is chosen from the test.

Validation starts 2026-02-09. The test starts 2026-10-20.
Scored games: train 638, validation 529, test 322.
Equal-strength home probability under the baseline home-court value is 0.6401.

| Period | Games | Brier | Brier interval | Log loss | Mean probability | Observed | Observed interval |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| train | 638 | 0.2371 | 0.2240–0.2502 | 0.6672 | 0.631 | 0.538 | 0.499–0.576 |
| validation | 529 | 0.1921 | 0.1777–0.2066 | 0.5679 | 0.633 | 0.565 | 0.523–0.607 |
| test | 322 | 0.2317 | 0.2093–0.2541 | 0.6578 | 0.619 | 0.516 | 0.461–0.570 |

Rating spread entering each season:

- 2025: 0 stored teams, mean 1500.0, standard deviation 0.0
- 2026: 30 stored teams, mean 1500.0, standard deviation 99.7

The 2026-27 test Brier is 0.2317 and the validation Brier is 0.1921. Their intervals do not overlap. The test is not a thin-history sample: 322 scored games come after a prior season. 292 of those games are still in the first 20 team-games of the new season. Mean home probability on the test is 0.619 against an observed rate of 0.516 (0.461–0.570). Equal strength is scored at 0.640 under the baseline home-court value.

Validation bucket 0.4–0.5 has 59 games, mean 0.456, observed 0.237, and the mean is outside the observed interval. The same test bucket has 32 games, mean 0.452, observed 0.406, and the mean is inside the observed interval. Test buckets whose mean falls outside the observed interval: 0.3-0.4, 0.7-0.8, 0.8-0.9.

### Validation-only Elo settings

Each row changes one baseline setting. A row can beat the baseline only when it scores the same validation games and improves both Brier score and log loss. None of these rows is applied to the test. Sending more than the single precommitted calibration to the test would use that period for selection.

| Setting | Games | Brier | Log loss | Beats baseline |
| --- | ---: | ---: | ---: | --- |
| k_10 | 529 | 0.2045 | 0.5954 | False |
| k_40 | 529 | 0.1868 | 0.5562 | True |
| home_50 | 529 | 0.1877 | 0.5593 | True |
| home_150 | 529 | 0.2036 | 0.5926 | False |
| regression_0.60 | 529 | 0.1921 | 0.5679 | False |
| regression_1.00 | 529 | 0.1921 | 0.5679 | False |
| min_games_5 | 529 | 0.1921 | 0.5679 | False |
| min_games_20 | 529 | 0.1921 | 0.5679 | False |

### Calibration

| Method | Attempted | Validation Brier | Validation log loss | Beats baseline | Sent to test |
| --- | --- | ---: | ---: | --- | --- |
| shrink_0.25 | True | 0.1987 | 0.5845 | False | False |
| shrink_0.50 | True | 0.2100 | 0.6104 | False | False |
| platt | True | 0.2148 | 0.6213 | False | False |
| isotonic | True | 0.1868 | 0.5567 | True | True |

Untouched test for `isotonic`: Brier 0.2316, log loss 0.7713, 322 games.
Raw Elo on that same test is the test row in the period table. The calibration is retained only when both test numbers are lower.

### Test probability buckets

| Bucket | Games | Mean probability | Observed | Error | Observed interval | Mean inside interval |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 0.1-0.2 | 2 | 0.179 | 0.000 | 0.179 | 0.000–0.658 | True |
| 0.2-0.3 | 20 | 0.258 | 0.350 | -0.092 | 0.181–0.567 | True |
| 0.3-0.4 | 39 | 0.354 | 0.179 | 0.175 | 0.090–0.327 | False |
| 0.4-0.5 | 32 | 0.452 | 0.406 | 0.046 | 0.255–0.577 | True |
| 0.5-0.6 | 37 | 0.553 | 0.432 | 0.120 | 0.287–0.591 | True |
| 0.6-0.7 | 58 | 0.649 | 0.569 | 0.080 | 0.441–0.688 | True |
| 0.7-0.8 | 69 | 0.750 | 0.594 | 0.156 | 0.476–0.702 | False |
| 0.8-0.9 | 55 | 0.845 | 0.727 | 0.118 | 0.598–0.827 | False |
| 0.9-1.0 | 10 | 0.914 | 0.900 | 0.014 | 0.596–0.982 | True |

### Robustness slices

These slices describe the baseline. They were not used to pick a model.

| Period | Slice | Games | Brier | Mean probability | Observed | Observed interval |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| validation | established_history | 529 | 0.1921 | 0.633 | 0.565 | 0.523–0.607 |
| validation | home_favorite | 415 | 0.1970 | 0.701 | 0.680 | 0.633–0.723 |
| validation | home_underdog | 114 | 0.1745 | 0.386 | 0.149 | 0.095–0.226 |
| validation | later_season | 529 | 0.1921 | 0.633 | 0.565 | 0.523–0.607 |
| test | early_season | 292 | 0.2279 | 0.621 | 0.510 | 0.453–0.567 |
| test | established_history | 322 | 0.2317 | 0.619 | 0.516 | 0.461–0.570 |
| test | home_favorite | 229 | 0.2406 | 0.723 | 0.607 | 0.542–0.668 |
| test | home_underdog | 93 | 0.2098 | 0.364 | 0.290 | 0.208–0.389 |
| test | later_season | 30 | 0.2692 | 0.599 | 0.567 | 0.392–0.726 |

Findings:

- Elo settings other than nba-elo-v1 were scored on validation only and were not applied to the 2026-27 test.
- Market prices are not inputs.
- Validation Brier is 0.1921 on 529 games. The untouched 2026-27 test Brier is 0.2317 on 322 games.
- On the test, mean home probability is 0.619 and the observed home-win rate is 0.516.
- The test mean probability sits above the 95 percent interval for the observed home-win rate.
- Test bucket 0.4-0.5 has 32 games, mean probability 0.452, observed rate 0.406, calibration error 0.046.
- Rating spread at each season's first game: 2025 std 0.0, 2026 std 99.7. The 2025 season starts from 1500.
- These validation-only settings beat raw Elo on both validation scores and were still not sent to the test: k_40, home_50.
- Season regression and the minimum-history cuts do not change validation scores. Validation ends before the 2026-27 season, and every team in that window already has a long record.

## Market benchmark

- No NBA historical moneyline is stored in this repository.
- The Elo replay does not read sportsbook or Kalshi prices.
- A fair comparison needs a devigged moneyline captured before tipoff for the same official game id.
- The project notes describe The Odds API historical archive as starting 2026-05-13 on a business plan. That archive was not purchased and was not called.
- Mapped games still have no stored pre-tip price, so the comparable set is empty.

The comparison record keeps `home_model_probability` separate from `home_no_vig_probability`. A row is comparable only when the game has an official id and the quote was captured before tipoff. No such quote is stored. There is no measured advantage over sportsbooks.
