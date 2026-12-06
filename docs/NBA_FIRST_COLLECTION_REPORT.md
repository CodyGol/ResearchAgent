# First NBA collection report

Checked at 2026-12-03T20:13:00Z. `nba-elo-v1` was not modified. No historical odds request was made. No observation was overwritten.

## Result

The first in-window collection has not happened. The reason is `before_window`.

The launch agent is loaded as `gui/501/com.researchagent.nba-collection`, with a 300-second interval. It has completed 2 runs, both with exit code 0. The later run, at 2026-12-03T20:12:52Z, recorded `skip_reason: before_window` and `requests_made: 0`. The log names the next tip as 2026-12-04T00:30:00Z and the window opening as 2026-12-04T00:10:00Z.

That cluster can be collected. The eligible games on the current games page are:

| Official id | Matchup | Tipoff | Window |
| --- | --- | --- | --- |
| 0022600337 | Washington at Miami | 2026-12-04T00:30:00Z | 00:10–00:20Z |
| 0022600338 | Cleveland at Chicago | 2026-12-04T01:00:00Z | 00:40–00:50Z |
| 0022600340 | Utah at Portland | 2026-12-04T03:00:00Z | 02:40–02:50Z |

Each window is its own request. Collection depends on this Mac being awake. A missed window will not be backfilled.

## What the earlier API calls were

Two current-slate requests succeeded before this check, at 2026-12-03T19:48:58Z and 2026-12-03T19:52:55Z. Each reported `x-requests-last: 1`. Credits consumed: 2. Remaining balance on the second response: 498. Historical calls: 0. The scheduled ticks since then consumed 0 credits.

Those responses returned 7 events. All 7 had both moneylines and a bookmaker timestamp. Nine books were present: betmgm, betonlineag, betrivers, betus, bovada, draftkings, fanduel, lowvig, mybookieag.

The three official games above were stored from that slate. Every one of those rows has `window: before_window` and `status: outside_window` or an earlier unmatched status. `comparable` is false on all 49 stored rows. A successful odds response is not a valid model-versus-market comparison. Valid matched comparisons: 0.

## Integrity of the stored rows

The joins use the official game ids `0022600337`, `0022600338`, and `0022600340`. Each game has an `nba-elo-v1` probability generated at 2026-12-03T19:52:55Z, nine sportsbook rows with both American prices, one no-vig consensus, and two Kalshi contracts.

The newest bookmaker timestamp on each game is 2026-12-03T19:49:51Z, which is before the prediction timestamp. No stored book is after the model cutoff. The three consensus probabilities plus their away complements sum to 1.

Kalshi asks are stored separately from last trade. On `KXNBAGAME-26DEC03UTAPOR-UTA` the ask is 0.2200 and the last trade is 0.2100. The other five contracts happen to show the same number in both fields. The ask is the derived executable price, and the last trade remains its own field. All six Kalshi rows are `outside_window`, so none is a valid in-window book.

Three earlier rows remain `odds_unmatched`, and four remain `kalshi_unmatched`, from the first join attempt. They were not deleted.

No outcome row exists. The three games have not tipped, so there is no official final to reconcile. Repeated reconciliation and preservation of a pregame row across that step are unproven on a live final.

## Infrastructure

No new scheduler or service was added. The local agent stays as it is. A weekly review command already exists, `uv run python scripts/report_nba_data_quality.py`. It was not given its own schedule.

## Still unproven

- An in-window odds request for one of these official games.
- A sportsbook consensus with status `valid`.
- A Kalshi book captured inside the same window.
- A final score appended by official game id, and a second reconciliation that leaves the pregame row unchanged.
