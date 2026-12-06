# NBA prospective data quality

Champion remains `nba-elo-v1`. This report does not recompute the locked 2026-27 test and does not call a provider.

Regenerate it with:

```
uv run python scripts/report_nba_data_quality.py
```

Append official finals from the NBA.com games page without editing pregame rows:

```
uv run python scripts/reconcile_nba_outcomes.py
```

A saved league-schedule document can be reconciled the same way:

```
uv run python scripts/report_nba_data_quality.py --finals path/to/official_finals.json
```

## Workflow

The collector is `uv run python scripts/collect_nba_prospective.py`. It reads the NBA.com games page, then decides whether any official game is inside the 20-to-10-minute window before tip. Games in that window share one current US moneyline request. The historical endpoint is refused.

A run outside the window appends a skip row and does not call the odds provider. A 401, 403, or 429 stops the cluster. A transport failure or a 5xx response may be retried twice in that same run. Quota remaining below 1 credit skips the request. A game that already has an in-window sportsbook row is not requested again.

Cloud Scheduler and GitHub Actions are not used. A local launch agent is described in `docs/NBA_COLLECTION_OPERATIONS.md`. That document is the record of whether the agent is loaded. Game coverage and official finals are in `docs/NBA_GAME_LIFECYCLE.md`.

Final scores are a new `outcome` row keyed by the official game id. Repeating the command with the same score is a duplicate. Postponed, canceled, suspended, unresolved, and conflicting results are separate statuses. Pregame probabilities and prices stay on their original rows.

## Current log

Official games with at least one stored row: 3.
Collection runs: 69. Provider requests: 3. HTTP 200 responses: 3. Credits consumed (`x-requests-last` sum): 3. Historical calls: 0.
Skipped runs: 66.
Model rows: 7. Valid in-window sportsbook rows: 9. Valid in-window Kalshi rows: 2. Matched pregame comparisons: 1.
Final outcomes stored: 3. Games without a final outcome row: 0.
Games missing an Elo prediction: none.
Bookmakers stored: betmgm, betonlineag, betrivers, betus, bovada, draftkings, fanduel, lowvig, mybookieag.

Observation statuses:

- `final`: 3
- `kalshi_unmatched`: 4
- `missed_window`: 2
- `odds_unmatched`: 3
- `outside_window`: 42
- `valid`: 13

Alerts from the current log:

- `odds_unmatched 0022600337`
- `kalshi_unmatched 0022600337`
- `odds_unmatched 0022600338`
- `kalshi_unmatched 0022600338`
- `odds_unmatched 0022600340`
- `kalshi_unmatched 0022600340`
- `kalshi_unmatched 0022600340`

## Remaining risks

- The NBA.com games page is the identity source because the league CDN schedule returns HTTP 403. A page change can stop identity before any odds call.
- The odds commence time has been 10 minutes after `gameTimeUtc`. The join requires both teams and exactly one event inside that gap. A second event is rejected rather than guessed.
- A local launch agent runs every five minutes while the Mac is awake. It does not replay ticks missed during sleep. One collected cluster does not make automatic collection reliable.
- Kalshi contracts that do not name both teams are stored as unmatched. They are not turned into sportsbook probabilities.
- Official finals come from the NBA.com games page and are matched by official game id. A passed tipoff is not treated as a final score.
- The free-plan quota is finite. The collector will not start a request when the last recorded remaining balance is below 1.
