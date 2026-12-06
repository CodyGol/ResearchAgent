# NBA collection operations

Champion remains `nba-elo-v1`. This document does not change probabilities. The historical odds endpoint is not called. No additional API plan is purchased.

## Recommendation

Recorded before any scheduler was installed.

The existing Cloud Run service `research-agent-v2` is the public research agent. Its Secret Manager API is disabled, and a collection route on that service would be a new public endpoint. A separate Cloud Run job would also need a new image, a durable store, and a Cloud Scheduler job.

GitHub Actions can run on a schedule, and the repository remote is `CodyGol/ResearchAgent`. A hosted runner has no durable disk. The season log is the append-only JSONL in this checkout. A scheduled workflow would lose observations unless it gained a new store or pushed commits. The collector is not on `origin/main`.

The local checkout already has the collector, the quota ledger, the observation log, and the odds key in `.env`. A user launch agent runs that same command every five minutes. It adds no cloud service and no recurring fee. That is the scheduler.

Cloud Scheduler and a GitHub Actions cron are not installed.

## Scheduling architecture

`scripts/nba_collection_tick.py` takes an exclusive file lock, drains the local journals, runs `scripts/collect_nba_prospective.py`, and drains again before it releases the lock. The collector reads the NBA.com games page for the selected league date and calls `decide_collection`. The local JSONL remains the first write. Supabase receives only lines that are already on disk, through `nba_collection_insert_observation` and `nba_collection_insert_run`. Running `scripts/collect_nba_prospective.py` directly takes the same lock (the tick hands its own lock to the child through `NBA_COLLECTOR_LOCK_HELD=1`). A second process that cannot take the lock appends `duplicate_invocation` and does not drain or call a provider. That append takes a separate journal lock only for the duration of the one-line write and fsync, so it does not wait for the collecting tick to finish. Outcome reconciliation takes the collector lock before it appends, then drains before it releases the lock. Drain the journals without collecting:

```
uv run python scripts/sync_nba_journal.py --dry-run
uv run python scripts/sync_nba_journal.py
```

The dry run acquires the collector lock, counts complete lines after the cursor, and does not call Supabase. The apply command uses the same lock and the existing journal drain. Neither command calls the Odds API, Kalshi, or `collect_nba_prospective.py`. The cursor is `data/nba/prospective/supabase.cursor`. It stores a byte offset and a SHA-256 prefix for each journal and moves only after `persisted` or `duplicate`.

An invocation collects only games inside the existing window: tip minus 20 minutes through tip minus 10 minutes. Those games share one current US moneyline request. Outside that window the process appends a skip row and does not call the Odds API.

A manual refresh is separate from that tick. `scripts/refresh_nba_slate.py` and `POST /nba/refresh` take the same collector lock, append missing finals from NBA.com games pages through yesterday, then make at most one current US h2h request. There is no retry. Two guards run first and send no request when either trips: the credit floor (below) and a cooldown of `NBA_MANUAL_REFRESH_COOLDOWN_SECONDS` (default 600; `0` turns it off) since the newest ledger run that made an odds request. A blocked refresh returns 409 with the reason. A ledger that cannot be read also blocks it. A quote is `in_window` only when the real collection time is inside tip minus 20 minutes through tip minus 10 minutes. Every other manual quote stays `outside_window`. The button on `/games` posts through the Next route and shows a confirmation before that credit is spent. `NBA_REFRESH_TOKEN`, or `SPORTS_INGEST_TOKEN` when the refresh token is unset, must match `x-nba-refresh-token`. With neither token set, only a local caller is accepted.

## Read-only live URL

`NBA_READ_SOURCE` selects where `GET /nba/games` and `GET /nba/games/{id}` read observations. `journal` (default) reads `data/nba/prospective/observations.jsonl`. `supabase` reads `nba_collection_observations` through PostgREST with `httpx`, using `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` (or `SUPABASE_KEY` when that name is unset). Migration 007 grants `SELECT` on the table to `service_role` only. The `payload` column is the journal line, so both sources validate into the same observation model and pass through one canonical ordering (observation time, kind, bookmaker or ticker, id). The list read pages with `limit` and `offset` and checks the `Content-Range` total. The single-game read filters by `official_game_id` and adds the final outcome rows, because a game's pregame form uses finals from other games.

A missing credential returns 503. A failed or incomplete read returns 502. Neither returns empty markets. With `NBA_READ_SOURCE=supabase`, `POST /nba/refresh` returns 403 unless `NBA_REFRESH_TOKEN` is set and sent as `x-nba-refresh-token`. `SPORTS_INGEST_TOKEN` and the local-host exception do not apply there. `GET /nba/games` returns `refresh_enabled`, and the Refresh button renders only when it is `true`. The image ships `data/nba/bref_completed_games.json` and `data/nba/nba_com_games_schedule.json`. It does not ship `data/nba/prospective/`. Refresh and finals stay on the Mac: `uv run python scripts/refresh_nba_slate.py` appends to the local journal and drains to Supabase, which the live URL then reads.

Edge security on the public service. CORS allows only the origins in `ALLOWED_ORIGINS` (comma-separated). It defaults to `https://research-agent-swart.vercel.app` and `http://localhost:3000`, and a wildcard or a non-http(s) entry stops the service at startup. `POST /research` runs the paid LLM and search pipeline, so it returns 403 unless `RESEARCH_API_KEY` is set and the caller sends the same value in `X-Research-Key`. With the variable unset the endpoint is off. The Next route `/api/research` does not send a key and therefore receives that 403. The read-only `GET /health`, `GET /nba/games`, and `GET /nba/games/{id}` need no key.

A manual refresh also stores the champion `nba-elo-v1` estimate for each priced game. It uses every stored final that began before the tip, the same input as the collector. A thin history stores an abstained prediction. An unexpected error in that step is not swallowed: it stops the refresh with a traceback, after the odds request has been recorded in `runs.jsonl`.

The games page is one league date, not the full 2026–27 calendar. Each tick discovers the clusters on that page. When the league date rolls, the next page's clusters become visible. Matching and the 10-minute commence gap are unchanged.

## Matchup Snapshot (team stats and injuries)

`GET /nba/games` returns `matchup_summary` per game and `GET /nba/games/{id}` returns `matchup_snapshot`. Both fields are additive and every part can be `null`.

Computed on read from data already stored, with no provider call:

- **Rest and fatigue** come from the stored schedule using Eastern slate dates. `rest_days` is `0` for a back-to-back, `null` when the team has no earlier game. `is_3_in_4` is true when this is the third game in four calendar days. `rest_edge` is `home.rest_days - away.rest_days`. Canceled and postponed games are not counted.
- **Line movement** runs from the earliest to the latest stored consensus row for the game, including `outside_window` rows such as an overnight line (statuses `valid` and `outside_window`; a row needs a no-vig home probability). It reports `open_home_prob`, `current_home_prob`, `home_prob_delta`, `observation_count` (distinct consensus timestamps), `first_observed_at`, and `last_observed_at`. "Open" is the first stored observation, not the market opening.

Fetched by `scripts/refresh_nba_slate.py` (and `POST /nba/refresh`) after pricing, then stored as snapshots:

- **Team stats** from `nba_api` `LeagueDashTeamStats` for the current season: ORtg, DRtg, and net rating for the season, last 10, home, and road; pace, eFG%, TOV%, OREB%, DREB%, FTr, and 3PAr. Player minutes and usage come from `LeagueDashPlayerStats`.
- **Injuries** from the league's official injury report PDF, fetched and parsed in pure Python by `services/nba/injury_report.py` (`pypdf`; no Java). The league publishes a report every 15 minutes at `https://ak-static.cms.nba.com/referee/injury/Injury-Report_{YYYY-MM-DD}_{HH}_{MM}{AM|PM}.pdf`, with the clock in `America/New_York`, 12-hour and zero-padded (`05_00PM`, `12_30AM`). The fetcher probes the current quarter-hour and walks back up to 12 hours, newest first. A slot with no report answers `403 AccessDenied`; that, a 404, a body that does not start with `%PDF-`, a truncated file (a page missing from its `Page N of M` footer), and a header time that differs from the slot are all skipped for an older slot. The stored `report_at` is the report's own publish time, never the fetch time, and an older report is used only under its own time. Three network failures stop the probe early and surface as a retryable warning. `on_off_net_rtg` is a contract field that is `null` until a source for it is added.
  - Team states stay distinct. `NOT YET SUBMITTED` means unknown (`submitted: false`). A team row with no listed player means submitted with no listed injuries (`submitted: true`, no players). Listed players mean submitted with injuries. A team missing from the report is not present and reads as unknown. Availability is never inferred from a missing record.
  - Words are placed by their PDF coordinates (pypdf's `layout` mode reverses the vertical order of this PDF). Game date, time, matchup, and team print once per block, carry forward across rows and pages, and a reason that wraps, or breaks across a page, is rejoined to its player. A layout the parser does not recognize raises instead of guessing.

`nba_api` and `pypdf` are in the optional `collector` extra (`uv sync --extra collector`) and are not in the Cloud Run image. A fetcher that fails adds a warning to the refresh summary and the run continues, so odds and Kalshi pricing are never blocked. A team that has not submitted its report, a team missing from the report, and a report for a different game date all read as `null`, which means unknown, not healthy.

Pre-window Kalshi display. Kalshi rows collected outside the window already store the full book (`yes_ask`, `no_ask`, sizes) and keep their `outside_window` classification; nothing about storage changed. The read layer (`market.latest_*` on the slate and on `GET /nba/games/{id}` as `market`) offers a pre-window Kalshi ask only when the row has both a YES and a NO ask and names the home or away team, and it reports the Kalshi observation time (`latest_kalshi_observed_at`) next to the consensus time (`latest_observed_at`). The last-traded price is never used. The frontend shows a muted `Pre-window` ask with its age; a net edge appears, muted and marked historical, only when the two observations are within 5 minutes of each other (one refresh run). Observations further apart show both ages and no net edge, and a missing or unreadable time shows the ask as `Historical`. A pre-window figure is never highlighted.

## Estimated net edge (Kalshi fee)

The comparison of sportsbook consensus with a Kalshi ask is shown net of an estimated Kalshi taker fee. It is a comparison, not a recommendation, and the fee is an estimate: the schedule can change and the exchange's fee API is not called.

```
fee           = round_up_to_$0.0001( M × 0.07 × C × P × (1 − P) )
effective_ask = executable_ask + fee / C
gross_edge_pp = (consensus_probability − executable_ask) × 100
net_edge_pp   = (consensus_probability − effective_ask) × 100
```

`P` is the executable YES ask in dollars, `C` the contract count (the market block assumes 1), and `M` the multiplier from `KALSHI_FEE_MULTIPLIER` (default 1, above 0 and at most 10). Per contract at one contract the fee is 0.63¢ at 10¢ and 90¢, 1.32¢ at 25¢ and 75¢, and 1.75¢ at 50¢. `services/nba/kalshi_fees.py` holds the arithmetic in `Decimal`; the last-trade price is never used as an ask.

The market block (`market` on the slate and on `GET /nba/games/{id}`) gains additive fields: `kalshi_home_fee`, `kalshi_away_fee`, `latest_kalshi_home_fee`, `latest_kalshi_away_fee` (per-contract dollars, beside the ask they price), plus `kalshi_fee_multiplier`, `kalshi_fee_contracts`, and `kalshi_fee_basis` (`estimated`). Asks, consensus, and the `in_window` / `outside_window` classification are unchanged, so the raw edge remains computable from the stored fields.

The frontend shows `Est. net edge` as the primary figure with `+2.4 pp gross − 1.6 pp est. fee` beneath it. A net edge is computed only when the Kalshi ask is executable and in window, the fee came from the backend, and the Kalshi and consensus observation times are known and within 5 minutes of each other; otherwise it shows `—`, never `0`. Against an older backend with no fee fields it shows the gross figure and `est. fee unavailable`. The amber highlight needs a net edge of at least 1.0 pp (judged on the displayed one-decimal value), so +1.5 pp gross at 50¢ (−0.25 pp net) is not highlighted. The old ask-minus-consensus difference stays on the cell as `data-edge-delta`.

Storage: local append-only `data/nba/prospective/matchup_snapshots.jsonl`, and the Supabase table `nba_matchup_snapshots` (migration 008, not applied by any code). The newest local snapshot of each kind is pushed after each refresh, and a repeated snapshot id is ignored. With `NBA_READ_SOURCE=supabase` the API reads the newest row of each kind (cached 60 seconds). A missing table or any read failure returns `null` for those parts and never fails the request.

## Research checkpoints (off by default)

A checkpoint is one extra current US h2h request before the normal window, so a pre-window consensus can be compared with the later in-window one. It never changes `in_window` collection, and with the settings below unset the collector does not read the ledger for checkpoints and spends nothing extra.

| Setting | Default | Meaning |
| --- | --- | --- |
| `NBA_CHECKPOINT_MINUTES` | empty (off) | Minutes before tip, for example `60,30`. Values 10 to 20 are accepted and ignored because the normal window already covers them. Allowed range 10 to 180; anything else stops checkpoints with a printed `checkpoints refused` and no request. |
| `NBA_CHECKPOINT_CREDIT_CAP` | `0` (off) | Total credits checkpoints may ever use, counted from `research_checkpoint` rows. |
| `NBA_CHECKPOINT_GAME_IDS` | empty (all) | Comma-separated NBA.com game ids to limit checkpoints to. |

A checkpoint is due from its minute until 7 minutes later, for scheduled games that have not started. Games that tip together share one request. Each (tip, minute) pair is attempted once: its key is stored in `skip_reason` of the `research_checkpoint` run row, written before the request, so a tick repeated for any reason, and a failed attempt, never send it again. A checkpoint is never retried and does not use the window retry budget. The credit floor and the cap both apply. Checkpoint quotes are stored as `outside_window` with `checkpoint:<minutes>` in `detail`; Kalshi is fetched in the same step and is free. Example: `NBA_CHECKPOINT_MINUTES=60,30 NBA_CHECKPOINT_CREDIT_CAP=6`.

## Invocation frequency

The launch agent interval is 300 seconds. A night with several tip times still costs one odds request per cluster, and only if the machine is awake during that cluster's 10-minute window.

## Cost

One current US h2h request is 1 credit. Kalshi and the games page are not Odds API credits. The launch agent itself has no charge. The last recorded balance is on the collection run row. The collector and the manual refresh refuse a request when sending it would leave the balance below `ODDS_CREDIT_FLOOR` (default 25, so the last 25 credits are kept). The balance is the newest `credits_remaining` from a provider header in `runs.jsonl`; credits spent are recorded from `x-requests-last` and are assumed to be 1 only when the header is missing. Every run row also stores `requested_at` (when the request was sent), `attempt` (1 for the first try), `mode`, `http_status`, and `run_id`. `requested_at` and `attempt` have no typed column in migration 007; they ride in the row's `payload` (the insert function stores the line whole), so the schema is unchanged and older rows read as before (`LedgerRun` extends `CollectionRun` with them). A season of clusters can use more credits than the free monthly allowance. This phase does not buy more.

## Security model

There is no collection HTTP endpoint. The odds key stays in `.env` and is passed as a request parameter inside the process. Logs print status codes and credit headers, not the key. The agent runs as the logged-in user. The plist contains no credentials. Overlapping ticks exit with `duplicate_invocation` and do not start a second provider call.

## Retry behavior

Inside one window, a transport error, a 5xx response, or an HTTP 200 that is not an event list (`partial_response`) may be retried `ODDS_MAX_RETRIES` times (default 1, at most 2), after `ODDS_RETRY_BACKOFF_SECONDS` (default 5). The credit floor is checked again before each retry. HTTP 401, 403, and 429 are fatal and are not retried. The launch agent does not restart the process on failure. The next interval is a new decision, and the quota, fatal, and retry-limit checks still apply. Failures count across ticks inside the same window, so retries cannot exceed the limit for that window. Manual refresh and checkpoints are never retried.

## Failure handling

| Condition | Recorded reason | Odds API |
| --- | --- | --- |
| Games page unavailable or empty | `schedule_unavailable` | not called |
| Before the window | `before_window` | not called |
| No future games on the page | `no_eligible_games` | not called |
| Window already closed | `window_passed` | not called |
| Sending would breach the credit floor | `quota` | not called |
| 401, 403, or 429 | `provider_rejected` on the next decision | not called again |
| 5xx or transport, after the retry limit | `retry_limit` | stopped |
| HTTP 200 that is not an event list | `partial_response` | that response only |
| Kalshi request failed | `kalshi_request_failed` on the observation | unchanged |
| No Elo prediction supplied | `model_missing` | unchanged |
| Second overlapping process | `duplicate_invocation` | not called |

## Availability

A local scheduler cannot guarantee collection while the Mac is unavailable. `StartInterval` does not replay fires that occur during sleep. The next tick after wake makes one fresh decision. If the window has closed, the Odds API is not called and the game is recorded as `missed_window` with reason `machine_unavailable`. A failed request during the window is `provider_failure`.

Sleep settings were read on 2026-12-04 and were not changed. Idle sleep is 1 minute on battery and on AC power. The collector does not run `pmset`.

When a tick is already running and a tip is inside the next 30 minutes through its window close, that process starts `caffeinate -i` until the window closes and posts one local notification. The assertion does not wake a sleeping Mac and does not change system sleep settings. The measured gaps and the per-game lifecycle are in `docs/NBA_GAME_LIFECYCLE.md`.

One in-window cluster has been collected. Automatic collection is not reliable across tip clusters until more windows are observed.

Official finals are appended with:

```
uv run python scripts/reconcile_nba_outcomes.py
```

Coverage is regenerated with:

```
uv run python scripts/report_nba_lifecycle.py
```

## Manual recovery

A missed window is not backfilled. The historical endpoint stays closed. To collect a cluster that is open now:

```
uv run python scripts/nba_collection_tick.py
```

Then regenerate the quality report:

```
uv run python scripts/report_nba_data_quality.py
```

## Monitoring

Skip reasons and credit headers are appended to `data/nba/prospective/runs.jsonl`. Observations stay in `data/nba/prospective/observations.jsonl`. The launch agent writes `data/nba/prospective/launchd.log`. Alerts for a missed window, a failed odds request, an unmatched game, a Kalshi failure, and a missing final are listed by the quality report.

## Deployment and rollback

The agent label is `com.researchagent.nba-collection`. The plist in the repo is `ops/com.researchagent.nba-collection.plist`. Loading it is a local user agent, not a Cloud Run deploy.

Rollback:

```
launchctl bootout gui/$UID/com.researchagent.nba-collection
```

That stops future ticks. It does not delete observations.

## Verification

Checked on 2026-12-03 after the recommendation above was written.

A manual tick printed `odds_requests 0`, `skip before_window`, next tip `2026-12-04T00:30:00+00:00`, window opens `2026-12-04T00:10:00+00:00`. A second process started while the lock was held printed `duplicate_invocation` and `odds_requests 0`.

The user agent `gui/501/com.researchagent.nba-collection` was then loaded and kickstarted. Its log shows the same before-window skip and zero odds requests. `launchctl print` reported `runs = 1` and `last exit code = 0`. The agent is loaded and will fire every 300 seconds. It is not a Cloud Run deployment, and no in-window collection has run yet. The first eligible cluster opens at 2026-12-04T00:10:00Z.
