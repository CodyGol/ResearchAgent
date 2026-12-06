# Daily Sports Market Intelligence

Status: **NFL 2026 regular season Week 7 is the production-facing slate**. The research agent is unchanged. `/sports` shows that week only. The checked-in file has the official matchups and kickoffs and **no prices**. `POST /sports/slate/project` is still the only odds calculation. A manual command can persist one validated `the-odds-api.com` snapshot when Supabase is ready. There is no scheduler, no model probability, and no betting execution.

## Implementation log

| Date | What changed | Verification |
|------|----------------|--------------|
| 2026-10-20 | Audit only. Baseline before sports code. | `uv run pytest tests/`: **354 passed**. Root `test_supabase.py` (2 tests) was outside that path. |
| 2026-10-20 | Slice 0: `domain/sports.py`, `services/sports/`, `POST /sports/slate/project`, `tests/test_sports_market.py`. CI now runs the full suite instead of `tests/test_logic.py` only. | `uv run pytest`: **394 passed**, 4 warnings. Sports file: 38 tests. |
| 2026-10-20 | Slate UI. The projection now attaches open-to-latest movement only when two complete snapshots share one contract. `research-client` renders the slate from the backend. | `uv run pytest`: **395 passed**, 4 warnings (existing FastAPI `on_event` deprecation). `cd research-client && npm test`: **14 passed**. |
| 2026-10-20 | Fixture ingest. `FixtureSportsProvider` normalizes the checked-in slate into the existing quote contract. Snapshots are append-only in memory, or in Supabase after migration 002. `GET /sports/slate` reads the store. `?mode=fixture` keeps the frozen demo. | `uv run pytest -q --tb=line`: **408 passed**, 4 warnings (existing FastAPI `on_event` deprecation). `cd research-client && npm test`: **19 passed**. |
| 2026-10-20 | NFL Week 7 scope. Production ingest and `/sports` use `research-client/fixtures/nfl_week7_2026.json` (14 games, `quotes: []`). Stored reads filter to NFL, 2026, regular, week 7. Grading rules live in `services/sports/grading.py` and are not wired to a results feed. | `uv run pytest -q --tb=line`: **415 passed**, 4 warnings. Each warning is FastAPI `on_event` deprecated, from `api.py:64` and `fastapi/applications.py:4579`, raised when a test builds `TestClient`. `cd research-client && npm test`: **22 passed**. Vitest also printed the Vite CJS Node API deprecation. |
| 2026-10-21 | Data-quality gate. One basic Tavily search per Week 7 game. Snippets are classified and not stored. Eligible quotes: 0. | Baseline before the change: 415 backend, 22 frontend. After: `uv run pytest -q --tb=line` **421 passed**, 4 warnings (same FastAPI `on_event` deprecation). `cd research-client && npm test`: **22 passed**, plus the Vite CJS deprecation notice. |
| 2026-10-21 | Dry-run adapter for `the-odds-api.com`. One NFL request when `THE_ODDS_API_KEY` is set. The read-only command does not write snapshots. | `uv run pytest -q --tb=line`: **432 passed**, 4 warnings (same FastAPI `on_event` deprecation). `cd research-client && npm test`: **22 passed**, plus the Vite CJS deprecation notice. |
| 2026-10-21 | Authenticated dry run, one request. 14 of 14 Week 7 games matched. 756 selections, 378 eligible markets, nine books. Quota headers: last 3, used 3, remaining 497. No rows written. | No code change. The following week's 14 events were `outside_week7`. |
| 2026-10-21 | Manual append-only ingest: `scripts/ingest_nfl_week7_odds.py`. Eligible Week 7 observations only. Same observation key and price is a duplicate. Same key and a different price is a conflict and does not overwrite. Missing Supabase credentials or schema is a hard failure, not a memory fallback. The configured project has no `sports_events` table, so no live write was attempted. | Baseline before the change: **432 passed**. After: `uv run pytest -q --tb=line` **448 passed**, 4 warnings (same FastAPI `on_event` deprecation). `cd research-client && npm test`: **22 passed**, plus the Vite CJS deprecation notice. |

Assumptions chosen so work could continue:

- The shipped slate is **NFL · 2026 Regular Season · Week 7** (moneyline, spread, total). The NBA fixture remains the default of `FixtureSportsProvider()` so the original projection tests keep their prices. App ingest and the sports page use the Week 7 file. Soccer is still later. The math already accepts all three market shapes.
- Default margin method is **proportional** (raw implied probability divided by the sum of raw implied probabilities). It is a baseline, not a claim about the bookmaker's true margin.
- Published fair probabilities are rounded to 8 decimal places. The last selection absorbs the remainder so the vector sums to 1.
- A single bookmaker quote is not a consensus price.
- Pregame only. `in_progress` and `final` events are outside the analysis window.
- No proprietary model is published until it beats the market-implied baseline out of sample. Until then, readiness is `market_only` or `insufficient`.
- We store our own odds snapshots. We do not buy a historical-odds plan until closing-line research needs it.
- `fixture_fingerprint` is a first-sighting key, not a durable id. A postponed event keeps `SportsEvent.id` and changes `start_time`. Old forecasts stay archived and do not bind to the new kickoff.

## Odds snapshot persistence

`uv run python scripts/ingest_nfl_week7_odds.py` is the only writer for the Odds API. It requests `the-odds-api.com` once, keeps Week 7 events whose kickoff is still in the future, and inserts selections that passed the existing validation. The following week stays excluded. `captured_at` is the market `last_update`. `ingested_at` is the retrieval time.

The unique key is `observation_key` (provider, bookmaker, event, market, side, line magnitude, provider timestamp). The same key and price is a duplicate. The same key and a different price is a conflict: the stored price stays. A new line or a new timestamp is a new immutable row. One command stores one snapshot. Repeating it does not create a history unless the provider timestamp or the line changed.

Migrations `db/migrations/002_sports_quotes.sql` and `db/migrations/003_sports_week_scope.sql` must already be applied. The command probes those tables and does not migrate. Without `SUPABASE_URL` and `SUPABASE_KEY`, or without those tables, it exits 3 and writes nothing. It does not fall back to process memory. A mid-write database error stops the run and does not claim a rollback, because the PostgREST client inserts one row at a time. The unique constraint covers a concurrent duplicate.

The Odds API terms read on 2026-10-21 allow storage and derived display, and prohibit resale of the raw feed. They do not state a retention rule after the key is revoked. Details and the verification queries are in `docs/sports-data-quality.md`.

## 1. Audit (2026-10-20)

Verified against the repository. Historical descriptions that were not in the tree are marked missing.

### What works and should be preserved

- LangGraph pipeline in `graph.py`: router, fast path, decision framer, planner, researcher, evidence, claims, verification, critic, knowledge state, option evaluation, decision synthesis, writer.
- FastAPI `GET /health` and `POST /research` NDJSON streaming in `api.py`.
- Next.js research console at `research-client/` (one page) proxying `/api/research`, plus a `DecisionBrief` component.
- Pydantic domain models for sources, evidence, claims, and verification.
- Supabase schema for research runs and the evidence chain (`db/schema.sql`, `db/migrations/001_evidence_foundation.sql`). Persistence is optional when `SUPABASE_URL` / `SUPABASE_KEY` are unset.
- Claude via `ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL` (default `claude-sonnet-4-5-20250929`). Web search via `TAVILY_API_KEY`.
- LangSmith project name via `LANGCHAIN_PROJECT`. Tracing still depends on the process environment LangChain reads (`LANGCHAIN_TRACING_V2`, `LANGCHAIN_API_KEY`); those names are not fields on `Settings`.
- Docker → Cloud Run (`Dockerfile`, `cloudbuild.yaml`) and the Vercel-oriented Next.js app.
- Benchmark harness in `benchmarks/` and phase validation scripts. Core tests mock LLMs.
- Deterministic pieces worth copying: evidence span checks, knowledge-state buckets, decision-brief payload builder, cost metrics, PII redaction.

### What can be reused directly

- Research graph for sourced news briefs, with a sports prompt that cites passages and does not emit probabilities.
- Critic and knowledge-state patterns for “known / disputed / unknown”.
- Decision synthesis statuses (`recommend` / `tentative` / `insufficient_basis`) as the vocabulary for “no reliable conclusion”.
- NDJSON streaming if a brief is generated live. The slate itself should be a cached read, not a graph run.
- Supabase as the system of record. Add tables. Do not replace the evidence schema.
- `services/decision_brief.py` as the pattern for a deterministic presentation payload.

### What needs modification

- CI previously ran only `tests/test_logic.py`. It now runs `uv run pytest`.
- README and architecture docs said 244 tests. The pre-sports baseline was 354.
- The Writer still does not render `DecisionSynthesis` (pre-existing). Sports briefs should get their own payload rather than waiting on that gap.
- `FactDomain.SPORTS` in the fast path is a narrow winner lookup (Formula 1 domains). It is not a sportsbook product. Leave it frozen.
- CORS on the API allows every origin. Fine for local development. Tighten before a paid deployment.
- Supabase RLS policies in `db/schema.sql` allow all operations. The service role key must stay server-side.

### What is missing

- Schedules, odds, injuries, results, forecasts, and grading.
- User accounts, entitlements, billing, rate limits, and workspaces.
- Event page, daily brief, and performance page. The fixture slate UI is at `/sports`.
- Any validated win probability model.

### Technical debt that matters

- Decision artifacts are mostly state and metadata, not a user-facing report.
- Plan cache only (`ENABLE_CACHING`). No evidence cache.
- One Next.js route. No shared data layer on the client yet.
- `pyproject.toml` wheel packaging omits `api.py`; production runs from the Docker `COPY`, which does include `api.py` and `services/`.

## 2. Architecture

```mermaid
flowchart TD
    subgraph existing [Preserve]
        UI[Next.js research console]
        ResearchAPI["POST /research"]
        Graph[LangGraph evidence pipeline]
    end

    subgraph sports [New market layer]
        Ingest[Schedule and odds ingest]
        Raw[Raw quote records]
        Norm[Normalize and validate]
        Fair[Proportional margin removal]
        Slate["POST /sports/slate/project"]
        Brief[Sourced research brief]
        Archive[Pregame forecast archive]
        Grade[Brier and log loss]
    end

    UI --> ResearchAPI --> Graph
    Ingest --> Raw --> Norm --> Fair --> Slate
    Graph --> Brief
    Fair --> Archive --> Grade
```

Rules:

- Calculations and validation are ordinary functions. LLM calls are for source interpretation and prose, and they may not invent a probability.
- Layers stay separate: raw provider rows, normalized quotes, derived fair probabilities, model outputs, generated prose, graded forecast records.
- `POST /sports/slate/project` does not call a provider. It projects records the caller already has. Live ingest is a later adapter behind this same projection.

### Launch sequence

| Order | Sport | Markets | Why this order |
|-------|--------|---------|----------------|
| 1 | NBA | Spread, total, moneyline | Games on most days, so a daily product and an evaluation sample both accumulate quickly. Two-way markets match the code that landed first. |
| 2 | NFL | Spread, total, moneyline | Same contract shape as NBA. Fewer games, higher willingness to pay, in season at the same time. |
| 3 | Soccer, start with one league | Match result, totals, Asian handicap only when the line is trustworthy | Three-way math exists. Injuries and lineups need a second provider and a rights review. |

The page that ships now is one week, not a season-long product. Do not add other weeks until Week 7 odds and grading are real.

## 3. MVP specification

The product answers: what is on the slate, what changed, what the market implies, what a validated model says if one exists, and how sure that is.

### Screens

| Screen | First release behavior | Acceptance |
|--------|------------------------|------------|
| Daily slate | Upcoming events, start times in UTC plus a stated display zone, prices, freshness, missing-data warnings, readiness | A postponed game is visible and marked not analyzable. A stale price is not labeled current. |
| Event research | Matchup, sourced news, odds, implied probabilities, model only when validated, evidence links, what would change the view | Every factual sentence has a source, time, and URL. The page can say no conclusion is available. |
| Daily brief | What changed, which games are worth opening, what is unknown | Generated from stored snapshots and research runs. Not a list of picks. |
| Forecast performance | Archived pregame forecasts, Brier score, log loss, sample size | Forecasts are inserted before start and never updated. A postponement does not retarget an old forecast. |

### API

Landed:

- `POST /sports/slate/project`
  - Body: `generated_at`, `max_age_seconds`, `events`, `quotes`
  - Quotes carry `source_format` and `source_price`. Decimal odds are derived on the server.
  - JSON numbers for lines are rejected. Send strings.
  - Probabilities in the response are decimal strings.
  - `analysis_readiness` is `market_only` or `insufficient`.
  - Each market includes `movement` or `null`. Movement is the earliest complete snapshot of that contract compared with the latest. A different spread or total line is a different contract and gets `movement: null`.

Stored read:

- `GET /sports/slate` projects stored snapshots that match NFL, season year 2026, regular season, week 7. Other events stay in the store and are omitted from this response. The assessment clock is the request time, so an old snapshot becomes stale even if a refresh was attempted.
- The response envelope is `source`, `ingestion`, `projection`, `scope`, and `sites`. `scope` names the week, the bye clubs, the schedule source, and the retrieval time. `sites` is the venue for a neutral-site game. `ingestion.last_success_at` is the last run that stored or reconfirmed observations. A failed attempt leaves that timestamp alone. An ingestion attempt does not make an old quote fresh.
- `GET /sports/slate?mode=fixture` projects `research-client/fixtures/nfl_week7_2026.json` at `2026-10-21T01:45:00Z` and does not read the store. That file has no quotes, so every row is `insufficient` / `no_market_data`.
- `POST /sports/ingest` runs the Week 7 fixture provider once. It does not call a network. When `SPORTS_INGEST_TOKEN` is unset or blank, the route returns HTTP 503 before a provider is constructed or any data is written. When the token is set, the route requires header `x-ingest-token` and returns HTTP 401 for a missing or wrong value.
- `GET /api/sports/slate` proxies the stored read. `?mode=fixture` proxies the demo. The browser never receives a provider credential.
- `/sports/events/{id}` filters that same payload. It does not call the research graph.

NBA foundation, separate from this slate:

- `services/nba/schedule.py` reads the league schedule document. Games are keyed by the official NBA game id and the closed tricode registry. The synthetic `nba_slate.json` fixture is not a production source.
- `prepare_nba_moneylines` requests `basketball_nba` h2h odds and appends them to `sports_quote_observations` only when both sides match a canonical game by official name and tip time. The NFL request is unchanged.
- Kalshi game contracts, order-book snapshots, and trades are stored in the migration 005 tables. The executable YES entry is one dollar minus the best NO bid. The last trade is stored separately. Uncertain matches are rejected.
- Independent win probabilities live in `services/nba/elo.py`, `features.py`, `logistic.py`, and `evaluate.py`. They do not read sportsbook or Kalshi prices. Migration 006 stores predictions as new rows. The measured comparison and its data gaps are in `docs/NBA_PROBABILITY.md`. The identity crosswalk and the untouched-season check are in `docs/NBA_VALIDATION.md`. The empty sportsbook comparison and the unpromoted home-court study are in `docs/NBA_MARKET_COMPARISON.md`. The 40-game historical pilot and its credit result are in `docs/NBA_MARKET_PILOT.md`. Forward collection of live moneylines is in `docs/NBA_PROSPECTIVE_MARKET_DATA.md`. The quality report and reconciliation command are in `docs/NBA_DATA_QUALITY.md`. The local collection agent is described in `docs/NBA_COLLECTION_OPERATIONS.md`. Missed windows, sleep limits, and official finals are in `docs/NBA_GAME_LIFECYCLE.md`.

Not built yet:

- `GET /sports/slate?date=`
- `GET /sports/events/{event_id}`
- `POST /sports/briefs`
- `GET /sports/performance`

### Database

Migration `db/migrations/002_sports_quotes.sql` adds:

- `sports_events` — stable id, status, start time, provider ids. Status and start time may change. The id does not.
- `sports_quote_observations` — append-only. `observation_key` is provider, book, event, market, side, line magnitude, and `captured_at`. A retry with the same price is a duplicate. A different price at that key is rejected. Rows are not updated.
- `sports_ingestion_runs` — one row per attempt, including failures.

`captured_at` is when the price was observed. `ingested_at` is when this process wrote the row. `sports_ingestion_runs.finished_at` is the attempt clock. All three are `timestamptz` and stored in UTC.

Migration `db/migrations/003_sports_week_scope.sql` adds nullable `season_year`, `season_type`, `week`, `site`, and `neutral_site` on `sports_events`. All three scope columns are set together or left null. Apply 003 after 002 before a Supabase ingest of Week 7. Migration 002 enables row-level security and creates no policy. The backend service-role key bypasses RLS. The memory store keeps the fields without SQL. Neither migration has been applied.

Without `SUPABASE_URL` and `SUPABASE_KEY`, the store is process memory. It is deterministic and it disappears on restart. Apply both migrations in the Supabase SQL editor before pointing ingest at a project. Forecasts, grades, and briefs are still not tables. `PregameMarketBaseline` in `services/sports/grading.py` is the record to archive later: event and market identity, probability, quote ids, calculation version `proportional-margin-v1`, and the pre-kickoff timestamp. Grading uses Brier and log loss. A moneyline tie, a spread that lands on the number, and a total that lands on the number are pushes and stay out of the scored sample. A canceled event is void. A postponed, suspended, or non-final event is ungraded. The latest stored quote is not labeled a closing line.

No warehouse. No bet ledger.

### Acceptance for slice 0

- American `-110/-110` becomes fair probabilities 1/2 and 1/2, and the overround is still reported.
- An underround book does not receive fair probabilities.
- Incomplete, conflicting, unmirrored, stale, and future-dated quotes do not look current.
- Price movement requires the same selection and a strictly later timestamp. A new spread line is not a price move.
- Brier and log loss reject probabilities of 0 or 1 and reject an empty sample.
- A forecast issued at or after the recorded start time cannot be constructed.

## 4. Data sources

Prices below are from public pages read on **2026-10-20**. They will change. Confirm on the vendor site before paying.

| Provider | Role | Public price read that day | Use now? |
|----------|------|----------------------------|----------|
| [The Odds API](https://theoddsapi.com/pricing) | Odds for NBA, NFL, and later soccer | Free: $0, 25 requests/day, NFL+NBA+MLB moneylines only. Pro: $29/month, 20,000 requests/month, h2h, spreads, totals, 25+ sports. Business: $99/month, historical archive, Pinnacle, props. | **Pro is the first paid odds plan**, and only after the fixture-backed slate is useful. Free cannot serve spreads and totals. |
| [The Odds API historical](https://theoddsapi.com/guides/historical-odds-backtesting) | Backtests and closing lines | Included in Business. Archive described as starting **2026-05-13**. Rows record changes, not removals, so a last row is not automatically a closing line. | Do not buy for the MVP. Store our own snapshots. Label any future comparison “last observed”, not “closing”, unless a snapshot exists at the start. |
| [API-Football](https://www.api-football.com/pricing) | Soccer fixtures, lineups, injuries | Free 100 requests/day. Pro $19/month for 7,500/day. Ultra $29. Mega $39. | Not in the first sport. Do not treat their predictions endpoint as our model. |
| Official league or sportsbook sites | — | — | Do not scrape, store, or resell pages. Visibility in a browser is not a license. |

Rights, from the vendor text read that day, not a legal opinion:

- The Odds API terms allow storing the data, showing it in an application, and calculating derived values. They prohibit reselling the raw feed as a competing data API. [Terms](https://the-odds-api.com/terms-and-conditions.html).
- API-Football’s public terms distinguish dashboard subscriptions from RapidAPI subscriptions and restrict abusive traffic. Betting, broadcast, and redistribution rights are **not** cleared by this document. Counsel before soccer data is shown to paying users.
- Future configuration name, not read by the app today: `THE_ODDS_API_KEY`. Local tests use fixtures. Do not add the key until the client exists.

Early operating budget, before revenue: existing Cloud Run, Vercel, and Supabase, plus about **$29/month** for odds once ingest starts, plus current Anthropic and Tavily spend only when a brief is generated. The $99 historical tier is optional and not required to evaluate forecasts we archive ourselves.

Expected request volume on Pro: one odds request can return a league slate. Polling NBA every 15 minutes for 12 hours is on the order of 50 requests a day, far under 667/day. Cache the response. Do not poll per game.

## 5. Backlog

### P0

1. A licensed NFL odds adapter behind `SportsOddsProvider`, written from that vendor's current docs after the checklist below. The Week 7 fixture provider is `fixture_nfl_2026_regular_w7`. `FixtureSportsProvider()` with no scope is still the NBA file.
2. Apply migrations 002 and 003 in the Supabase project that production will use.
3. Cloud Scheduler in front of `POST /sports/ingest`, after `SPORTS_INGEST_TOKEN` is set. The manual command already exists. Do not schedule it until the feed is licensed.
4. Movement already comes from stored snapshots of one contract. A spread of −2.5 and a spread of −3.0 are different contracts.

### P1

1. Event page research. The route exists and only restates the stored market row. It does not retrieve sources.
2. Sports research workflow: retrieve sources, extract evidence with the existing validator, critique unsupported claims, synthesize a brief. The model is forbidden from outputting a probability. It must not overwrite a quote or a fair probability.
3. Archive the market-implied vector as a **pregame baseline** before kickoff, labeled as such. Do not call it a model forecast.
4. Results feed. The grade function exists. It has no score source.
5. Other NFL weeks, only after Week 7 has a licensed book.

### P2

1. Soccer match result for one league, after a rights check.
2. Calibration buckets and interval estimates once the sample is large enough to show them without theater.
3. Accounts, saved leagues, and a paid flag. Stripe only after someone asks to pay.
4. Closing-line comparison using our own near-start snapshot, or the Business historical plan if that comparison is the product.
5. B2B read API. This is blocked by the odds vendor’s ban on reselling raw odds.

## 6. Testing

| Layer | What it locks | Where |
|-------|----------------|-------|
| Unit | Parsing, margin removal, freshness, movement, scoring, forecast binding | `tests/test_sports_market.py` |
| Fixture contract | The NBA fixture's readiness, three market types, stale and one-sided rows, and same-contract movement | `tests/test_nba_slate_fixture.py` and `research-client/fixtures/nba_slate_projection.json` |
| Week 7 | Schedule identity, empty production quotes, line identity, no-vig, postponed status, ingest, grading | `tests/test_nfl_week7.py` and `research-client/fixtures/nfl_week7_2026.json` |
| UI | Rendering, empty, error, and malformed responses. No model-forecast field | `cd research-client && npm test` |
| Contract | `POST /sports/slate/project` JSON, including rejection of float lines and unsigned American prices | `tests/test_sports_market.py` |
| Existing regression | Research pipeline | `uv run pytest` |
| Ingest | Fixture contract, partial rejection, idempotent retries, timeout, malformed feed, freshness versus ingest time, same-contract movement | `tests/test_sports_ingest.py` |
| Later evaluation | Chronological split, no future rows in a past forecast, benchmark comparison | grading tests |
| Not in CI | Live LLM phase scripts | `scripts/validate_phase_*` |

Do not weaken an existing assertion to make the suite green. Do not report a backtest that was not run.

## 7. Four weeks

One person, part time, on the current codebase.

| Week | Deliverable |
|------|-------------|
| 1 | Fixture-backed slate UI is at `/sports`. The stored read and the fixture demo are both available. |
| 2 | Fixture ingest and append-only snapshots are in the repo. A licensed live feed is the next gate, not more UI. |
| 3 | Event page and one sourced daily brief for the games whose prices or status changed. The brief abstains when evidence is thin. |
| 4 | Pregame benchmark archive and a performance view with sample size. Grade only events that have a final result from an allowed source. Five real daily briefs reviewed by hand before any billing work. |

## 8. Commercial validation

The $25,000/month goal is a hypothesis. At a $39/month individual price it implies 641 paying subscribers before churn. At $149/month for a small newsletter or analyst desk it implies 168 accounts. Either path is a distribution problem, not a model problem.

Before building billing:

1. Use the product personally for 20 NBA game days. Keep a note of which screen you opened and which one you ignored.
2. Send the daily brief, manually, to 10 analysts or newsletter writers. Ask them to forward it or reply “stop”.
3. Offer a paid pilot only after at least three people ask what it costs. Suggested test prices: $39/month individual, $149/month for a publication. Change them if the conversations say something else.
4. Add Stripe, entitlements, and rate limits after the first paid yes. Not before.
5. B2B feeds and white-label dashboards wait until a buyer wants them and the odds license allows the specific delivery.

Legal questions for a qualified reviewer before charging users or advertising picks:

- Whether the product is treated as sports-wagering advice, a tipster service, or an analytical publication in the operating jurisdiction.
- Advertising rules if the site is promoted to people in the US, UK, or EU.
- Whether each data vendor’s license allows the exact display, storage, and customer type.
- Privacy policy and terms. A disclaimer does not create compliance.

## 9. Risks

| Risk | Why it matters | What we do now |
|------|----------------|----------------|
| Data license | A personal API plan may not allow a paid product or redistribution. | Fixture-first. Read the current terms before enabling a key. No scraping. |
| Historical odds are short | The Odds API archive, as described on 2026-10-20, starts 2026-05-13 and does not mark true closes. | No multi-year backtest. Archive forward from the day ingest starts. |
| False edge | An LLM probability, or a model fit on a small sample, will look smarter than the market. | Models cannot emit probabilities. Fair odds are labeled market-implied. ROI is not shown. |
| Stale or one-sided books | A missing draw or an old price can be presented as a view. | Readiness stays `insufficient`. Warnings are part of the payload. |
| Seasonality and retention | One week does not make a subscription. | Stay on Week 7 until the book and the grades are real. Do not imply an edge. |
| Distribution | Technical quality does not create 641 subscribers. | Manual briefs before features aimed at scale. |

## Slice 0 map

| Path | Role |
|------|------|
| `domain/sports.py` | Events, raw quotes, normalized quotes, forecast contract |
| `services/sports/odds.py` | Parse American, decimal, and fractional odds. Proportional margin removal |
| `services/sports/quality.py` | Completeness, freshness, conflict, line checks, movement |
| `services/sports/slate.py` | Pregame slate projection |
| `services/sports/scoring.py` | Brier, log loss, forecast-to-event binding |
| `services/sports/grading.py` | Pregame baseline grade: scored, push, void, ungraded |
| `services/sports/router.py` | Projection, stored read, and fixture ingest routes |
| `tests/test_sports_market.py` | Calculation and HTTP contract tests |
| `tests/test_nba_slate_fixture.py` | Checked-in NBA fixture through the projection endpoint |
| `research-client/app/sports/page.tsx` | Stored slate, with `?mode=fixture` for the demo |
| `services/sports/provider.py` | Provider port. Default fixture is NBA. `production_fixture_provider()` is Week 7 |
| `services/sports/ingest.py` | Callable ingest job |
| `services/sports/store.py` | Memory store and optional Supabase store |
| `services/sports/read_model.py` | Stored slate and fixture demo envelopes |
| `db/migrations/002_sports_quotes.sql` | Events, append-only quotes, ingestion runs |
| `db/migrations/003_sports_week_scope.sql` | Season, week, and site columns |
| `scripts/ingest_nba_slate.py` | NBA fixture command used by the original tests |
| `scripts/ingest_nfl_week7.py` | Week 7 schedule command |
| `scripts/probe_nfl_week7_discovery.py` | Bounded Tavily probe. Does not write quotes |
| `scripts/sports_data_quality_report.py` | Prints a report from a redacted run file |
| `docs/sports-data-quality.md` | Quote contract and the measured probe |
| `docs/sports-provider-evaluation.md` | Tavily versus advertised odds feeds |
| `research-client/app/api/sports/slate/route.ts` | Proxies `GET /sports/slate`. Does not calculate odds |
| `research-client/fixtures/nba_slate.json` | Frozen NBA events and synthetic quotes for the projection tests |
| `research-client/fixtures/nfl_week7_2026.json` | Verified Week 7 matchups and kickoffs. No prices |

## Ingest operations

Local command, from the repo root:

```bash
uv run python scripts/ingest_nfl_week7.py
```

That loads the Week 7 schedule into Supabase. It does not read an odds key and it does not invent prices. If Supabase is not configured, or the sports schema is not ready, the command exits 3 before writing. `uv run python scripts/ingest_nba_slate.py` still loads the NBA fixture for the original tests. Quote freshness uses `SPORTS_QUOTE_MAX_AGE_SECONDS` (default 1800). A successful rerun of a file that already has quotes reports duplicates and leaves historical prices in place. The Week 7 file has no quotes, so a rerun persists zero rows and keeps the 14 events.

| Failure | What is stored | What the slate says |
|---------|----------------|---------------------|
| Provider timeout or malformed body | No new quotes. The run is `failed`. | `last_success_at` stays on the previous good run. Quote freshness still uses `captured_at`. |
| One bad event or quote | The valid observations. The run is `partial`. | Rejected ids are on the run. The rest of the slate still projects. |
| Same observation again | Nothing new. Counted as a duplicate. | The open price and the later price both remain. |
| Same contract and timestamp, different price | The first price. The second is `conflicting_observation`. | The board does not flip to the rejected price. |
| Supabase unset | The Week 7 schedule command writes nothing and exits 3. Process memory is not presented as a persisted slate. | `GET /sports/slate` returns 503. Use `?mode=fixture` for the checked-in schedule. |
| Migration 002 or 003 not applied | The Supabase write fails and the run is `failed`. | No silent fallback that pretends the write succeeded. |

`/sports` shows the Week 7 scope even when the store is empty. After ingest, it lists the 14 games and says no quotes are stored. Fixture demo is `/sports?mode=fixture`. The page separates last successful ingestion time from each market's observation time. Market probabilities stay labeled market-implied or no-vig, and the page says they are not independent forecasts. A missing historical pair does not invent movement. A spread change of half a point is a new contract.

Scheduler, not deployed:

1. Apply `db/migrations/002_sports_quotes.sql` and `db/migrations/003_sports_week_scope.sql`.
2. Set `SUPABASE_URL`, `SUPABASE_KEY`, and `SPORTS_INGEST_TOKEN` on the Cloud Run service. Do not put the token or any future odds key in the Next.js app.
3. Create a Cloud Scheduler job that `POST`s `https://<service>/sports/ingest` with header `x-ingest-token` only after a licensed adapter replaces the empty fixture.
4. Poll one NFL Week 7 request on a conservative interval during the pregame window. Do not poll per game. Do not poll after the last kickoff just to look live. Confirm the vendor's request cost before choosing the interval.

## Before a live provider

Do not scrape sportsbook sites and do not add a paid client in this repo yet. The port is `SportsOddsProvider.fetch_upcoming()`. A future adapter must be written from that vendor's current response schema. Confirm all of these on the current terms before paying:

- NFL Week 7 moneyline, spread, and total coverage, including the books we would display
- Bookmaker coverage for those three markets, and whether both sides of each line are in one payload
- Polling limits, request cost, and whether one request returns the week
- Timestamp semantics: observation time versus the vendor's response time, and the expected delay
- Historical retention and the right to store the snapshots we collect
- Commercial display, derived no-vig probabilities, and redistribution
- Final scores and results, with a source and a timestamp, so a pregame baseline can be graded later
- Price of the plan that includes those markets
- Ban on reselling the raw feed

Advertised odds-provider prices and the 2026-10-21 Tavily probe are in [sports-provider-evaluation.md](sports-provider-evaluation.md) and [sports-data-quality.md](sports-data-quality.md). Neither provider has been called from this repo. `THE_ODDS_API_KEY` is not set. No sportsbook site is scraped. Search snippets are not quotes.

## Week 7 schedule

Verified on 2026-10-21T01:45:00Z from [NFL.com Week 7](https://www.nfl.com/schedules/2026/by-week/week-7) and the NFL Football Operations 2026 regular-season schedule. Printed times are Eastern. 22–26 Oct 2026 is still EDT (UTC−4). Fourteen games, all `scheduled`. No postponement was published, so none is in the fixture.

| Kickoff (UTC) | Away at home |
|---------------|----------------|
| 2026-10-23T00:15:00Z | Patriots at Bears |
| 2026-10-25T13:30:00Z | Steelers at Saints, Stade de France, Paris. Designated home is the Saints. `neutral_site` is true. |
| 2026-10-25T17:00:00Z | 49ers at Falcons, Bengals at Ravens, Buccaneers at Panthers, Giants at Texans, Colts at Vikings, Dolphins at Jets, Browns at Titans |
| 2026-10-25T20:05:00Z | Broncos at Cardinals |
| 2026-10-25T20:25:00Z | Packers at Lions, Rams at Raiders |
| 2026-10-26T00:20:00Z | Chiefs at Seahawks. The week table prints NBC*. The retrieved page does not define that asterisk. The kickoff is the printed 8:20 p.m. ET. |
| 2026-10-27T00:15:00Z | Cowboys at Eagles |

Bye clubs, derived as the league members absent from this week's slate: Buffalo Bills, Jacksonville Jaguars, Los Angeles Chargers, Washington Commanders. They are listed on the scope. They are not fake events.

Odds in the fixture: none. Prices seen on other sites during schedule research were not copied.

## Current limitations

- The production slate has matchups and kickoffs only. Market cards appear after a real snapshot. The page says prices are not estimated.
- The NBA fixture and its synthetic quotes remain for `POST /sports/slate/project` tests. They do not appear on `GET /sports/slate`.
- Without Supabase, snapshots live in the API process only. Restarting the API clears them. `?mode=fixture` still shows the schedule.
- `/sports` fails closed when the Python API URL is unset or the backend is down.
- Movement appears only when two complete snapshots of the same contract were stored.
- The event page does not load injuries, news, or the research agent. It says no availability report is stored.
- Grading is a function. There is no results feed, no archived baseline table, and no closing-line label.
- Cloud Scheduler is documented and not created.
- GitHub CI runs `uv run pytest` and `npm test` in `research-client`.
