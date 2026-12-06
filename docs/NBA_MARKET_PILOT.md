# NBA market pilot

Champion remains `nba-elo-v1`. The locked 2026-27 test is not recomputed. Home-court experiments are not promoted. Sportsbook prices were not fed back into Elo.

## Sample

Mapped 2025-26 games with at least 10 prior games for each team. Cells are month, pregame favorite or underdog, and absolute rating difference above or below 100. Games are ordered by team id and source key. A team appears at most three times. Final scores are not used.

October 2025 is absent because a team needs 10 prior games before it enters the sample. That filter uses the count of completed games, not the margin or the winner.

Games selected: 40. Snapshot requests planned: 39. Expected credits: 390.
HTTP 200 responses this run: 0. Reused stored snapshots: 0. Reported per-request credit header values: 0.

Endpoint: `https://api.the-odds-api.com/v4/historical/sports/basketball_nba/odds`.

| Official id | League date | Matchup | Role | Rating band | Pregame home probability | Snapshot request |
| --- | --- | --- | --- | --- | ---: | --- |
| 0022500242 | 2025-11-17 | ind at det | home_favorite | large | 0.81920170 | 2025-11-17T23:55:00Z |
| 0022500266 | 2025-11-20 | phi at mil | home_favorite | small | 0.63035696 | 2025-11-21T00:55:00Z |
| 0022500050 | 2025-11-21 | was at tor | home_favorite | large | 0.81586196 | 2025-11-22T00:25:00Z |
| 0022500276 | 2025-11-23 | cha at atl | home_favorite | large | 0.77049646 | 2025-11-23T22:55:00Z |
| 0022500283 | 2025-11-24 | det at ind | home_underdog | large | 0.37605504 | 2025-11-24T23:55:00Z |
| 0022500061 | 2025-11-26 | nyk at cha | home_underdog | large | 0.49722606 | 2025-11-26T23:55:00Z |
| 0022500069 | 2025-11-28 | cle at atl | home_favorite | small | 0.64079856 | 2025-11-29T00:25:00Z |
| 0022500072 | 2025-11-28 | orl at det | home_favorite | small | 0.72116273 | 2025-11-29T00:25:00Z |
| 0022500312 | 2025-12-01 | cha at bkn | home_favorite | small | 0.59299629 | 2025-12-02T00:25:00Z |
| 0022500323 | 2025-12-02 | okc at gsw | home_underdog | large | 0.44681972 | 2025-12-03T03:55:00Z |
| 0022500327 | 2025-12-03 | lac at atl | home_favorite | large | 0.79366957 | 2025-12-04T00:25:00Z |
| 0022500330 | 2025-12-03 | sac at hou | home_favorite | large | 0.81107175 | 2025-12-04T00:55:00Z |
| 0022500348 | 2025-12-05 | phi at mil | home_favorite | small | 0.58083794 | 2025-12-06T00:55:00Z |
| 0022500397 | 2025-12-21 | tor at bkn | home_underdog | large | 0.48226111 | 2025-12-21T22:55:00Z |
| 0022500407 | 2025-12-22 | orl at gsw | home_favorite | small | 0.58754052 | 2025-12-23T02:55:00Z |
| 0022500448 | 2025-12-29 | phx at was | home_underdog | large | 0.43649388 | 2025-12-29T23:55:00Z |
| 0022500503 | 2026-01-05 | chi at bos | home_favorite | large | 0.77645492 | 2026-01-06T00:25:00Z |
| 0022500587 | 2026-01-16 | chi at bkn | home_favorite | small | 0.53204020 | 2026-01-17T00:25:00Z |
| 0022500591 | 2026-01-16 | min at hou | home_favorite | small | 0.57952675 | 2026-01-17T02:25:00Z |
| 0022500015 | 2026-01-19 | okc at cle | home_underdog | large | 0.47395784 | 2026-01-19T19:25:00Z |
| 0022500662 | 2026-01-26 | mem at hou | home_favorite | large | 0.78515113 | 2026-01-27T00:55:00Z |
| 0022500700 | 2026-01-31 | min at mem | home_underdog | large | 0.44241882 | 2026-02-01T00:55:00Z |
| 0022500738 | 2026-02-05 | sas at dal | home_underdog | large | 0.39091561 | 2026-02-06T01:25:00Z |
| 0022500741 | 2026-02-06 | mia at bos | home_favorite | small | 0.74700633 | 2026-02-07T00:25:00Z |
| 0022500763 | 2026-02-09 | uta at mia | home_favorite | large | 0.79030171 | 2026-02-10T00:25:00Z |
| 0022500778 | 2026-02-11 | chi at bos | home_favorite | large | 0.80380854 | 2026-02-12T00:25:00Z |
| 0022500784 | 2026-02-11 | mia at nop | home_underdog | large | 0.49967438 | 2026-02-12T00:55:00Z |
| 0022500857 | 2026-02-26 | min at lac | home_favorite | small | 0.61494572 | 2026-02-27T02:55:00Z |
| 0022500891 | 2026-03-03 | nop at lal | home_favorite | large | 0.78792188 | 2026-03-04T03:25:00Z |
| 0022500922 | 2026-03-08 | nyk at lal | home_favorite | small | 0.54529339 | 2026-03-08T19:25:00Z |
| 0022500977 | 2026-03-15 | dal at cle | home_favorite | large | 0.86205601 | 2026-03-15T19:25:00Z |
| 0022501044 | 2026-03-23 | gsw at dal | home_favorite | small | 0.52821648 | 2026-03-24T01:25:00Z |
| 0022501066 | 2026-03-27 | lac at ind | home_underdog | large | 0.32131949 | 2026-03-27T22:55:00Z |
| 0022501076 | 2026-03-28 | sas at mil | home_underdog | large | 0.25536036 | 2026-03-28T18:55:00Z |
| 0022501105 | 2026-04-01 | phi at was | home_underdog | large | 0.32809233 | 2026-04-01T22:55:00Z |
| 0022501147 | 2026-04-06 | por at den | home_favorite | small | 0.73975549 | 2026-04-07T00:55:00Z |
| 0022501153 | 2026-04-07 | uta at nop | home_favorite | small | 0.75445737 | 2026-04-07T23:55:00Z |
| 0022501162 | 2026-04-08 | mem at den | home_favorite | large | 0.90266344 | 2026-04-09T00:55:00Z |
| 0022501182 | 2026-04-10 | okc at den | home_underdog | large | 0.46874594 | 2026-04-11T00:55:00Z |
| 0022501198 | 2026-04-12 | uta at lal | home_favorite | large | 0.91060041 | 2026-04-13T00:25:00Z |

## Retrieval

Comparable games: 0. Rejections: 40. Credits consumed: 0.

- `snapshot_not_retrieved`: 40

Failed requests:

- 2025-11-17T23:55:00Z: HTTP 401

## Later-slice comparison

The blend weight is chosen on the earlier 60 percent of comparable games, ordered by prediction time. The table is the later 40 percent only.

Status: `not_measured`.

- Fewer than 8 comparable games. Incremental value is not measured.

## Decision

No-go for a full archive purchase. The first historical request returned HTTP 401 with `HISTORICAL_UNAVAILABLE_ON_FREE_USAGE_PLAN` and `x-requests-last: 0`. The remaining 38 snapshots were not requested. Zero prices were stored. The current key is on the free plan, so this pilot cannot measure whether Elo adds information. A paid plan is the prerequisite for rerunning these same 39 snapshots (390 credits). The full season, about 7,660 credits, is not justified until that rerun produces comparable pre-cutoff prices and, on the later slice only, Elo has both a lower Brier score and a lower log loss than consensus, with a paired Brier-difference interval that excludes zero.
