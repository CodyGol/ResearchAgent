# Sports data quality

Status on 2026-10-21: the Week 7 schedule is verified and the odds math is tested. The system has **no eligible market quote**. It is not ready to display real NFL prices.

This note defines the quote contract, records one bounded discovery run, and lists gates that are still proposals. It does not add a model, a book, or a scheduler. The research graph is unchanged.

## What the code does today

| Layer | Behavior | Location |
|-------|----------|----------|
| Schedule | 14 NFL games, 2026 regular season, week 7. Kickoffs are UTC. Paris is a neutral site with the Saints as the designated home team. `quotes` is empty. | `research-client/fixtures/nfl_week7_2026.json` |
| Provider port | `SportsOddsProvider.fetch_upcoming()` returns events, raw quotes, and rejections. The only adapters are fixtures. The app entry point is `production_fixture_provider()`. | `services/sports/provider.py` |
| Odds math | American, decimal, and fractional prices become decimal odds. Proportional margin removal publishes 8-decimal probabilities that sum to 1. One-sided and underround markets do not get a fair probability. | `services/sports/odds.py` |
| Freshness and movement | A quote is current only when its `captured_at` is inside `SPORTS_QUOTE_MAX_AGE_SECONDS` (default 1800) of the assessment clock. Movement compares two complete snapshots of the same contract. A different spread or total is a different contract. | `services/sports/quality.py` |
| Persistence | Append-only. The same observation is a duplicate. A different price at the same contract and timestamp is rejected. `captured_at` and `ingested_at` are different columns. | `services/sports/store.py`, migrations 002 and 003 |
| Read path | `GET /sports/slate` filters to this week. `POST /sports/slate/project` is a pure function. The browser calls `GET /api/sports/slate` and does not calculate odds. | `services/sports/router.py`, `research-client` |
| Search | Tavily is the research agent's web search. `tools/search.py` calls it at `search_depth=advanced`. It is not an odds provider and it does not write quotes. | `tools/search.py` |
| Odds API dry run | One optional read of `the-odds-api.com`. Missing key, no HTTP. A response is validated in memory and not stored. | `services/sports/odds_api.py` |
| Grading | Brier and log loss exist. A push, void, or game that is not final stays out of the scored sample. There is no results feed. | `services/sports/grading.py` |

Known limits that this milestone did not remove: Supabase is used only when both credentials are set and the sports tables exist. A project without those tables returns an error on the stored read. Process memory is the fallback when credentials are absent. The latest stored quote is not a closing line.

## Quote contract

Five stages. A record may not skip one.

1. **Discovered candidate.** A URL was associated with a Week 7 event. It may be irrelevant. It is not a price.
2. **Parsed quote.** Event, market, selection, line, and raw price were read from structured fields. A regex over a paragraph does not qualify.
3. **Validated quote.** The parsed quote satisfies `RawOddsQuote`, the decimal odds match the raw price, and the line belongs to that market. Home and away match the schedule.
4. **Fresh, eligible quote.** The validated quote has a source-reported time, that time is not after retrieval (120 seconds of clock skew is the existing tolerance), and that time is inside the freshness window at assessment. Retrieval time is not copied into `captured_at`.
5. **Complete market.** Both sides of one contract are fresh and eligible: moneyline home and away; spread home and away at one handicap; total over and under at one number. Same bookmaker, same provider, mirrored line. Only then does proportional no-vig run.

Fields a source should supply, and what we do when it does not:

| Field | If missing |
|-------|------------|
| Event id and kickoff | Not this week's event. Do not attach the price to a similar team name. |
| Sport, season, season type, week | Required together. A bare week number is not a scope. |
| Market type | Reject. Moneyline, spread, and total are the only markets in this release. |
| Selection and the other side | One side can be stored as a raw observation and must not receive a no-vig probability. |
| Exact spread or total | Required for those markets. −2.5 and −3.0 are different contracts. |
| Raw price and its format | Reject. The server derives decimal odds. |
| Bookmaker or publisher | A page with no named book is not a book quote. Two books are not one consensus. |
| Source URL | Required for a discovered candidate. The current `OddsQuote` model does not have this column, so a search hit cannot be inserted. |
| Source-reported time | Reject. `bind_source_quote_time` refuses to use retrieval time. For the-odds-api.com, only the market `last_update` counts. Kickoff and the bookmaker object's timestamp do not fill a missing market time. |
| Retrieval time, UTC | Recorded on the discovery run. It does not refresh an older quote. |
| Validation status and reason | On the candidate or the ingestion rejection. A failure does not delete older rows. |
| Discovery-run id and raw evidence | The run file keeps the URL and the flags. It does not keep the snippet or the price. |

`OddsQuote.captured_at` remains the source-reported observation time once a licensed adapter exists. `ingested_at` remains the write time. The discovery run's `retrieved_at` is the search time.

## Measured discovery run

Command: `uv run python scripts/probe_nfl_week7_discovery.py`

Retrieved at `2026-10-21T02:24:45Z`. Fourteen requests, one per game, Tavily `search_depth=basic`, `max_results=3`, `include_answer=false`, `auto_parameters=false`. The research agent's advanced-search path was not used. The run file is `artifacts/sports/week7_tavily_probe.json`. Snippets and prices were dropped before the file was written.

Rerun the summary with `uv run python scripts/sports_data_quality_report.py artifacts/sports/week7_tavily_probe.json`.

| Measure | Result | Kind |
|---------|--------|------|
| Events targeted | 14 | measured |
| Events whose hits name both teams | 13 | measured |
| Events with zero hits | 1, Colts at Vikings | measured |
| Events with a bookmaker domain | 1, a BetMGM blog URL on Bengals at Ravens. Home/away was not explicit. | measured |
| Unambiguous moneyline signal | 0 | measured |
| Unambiguous spread signal | 1, a Cleveland.com hit on Bengals at Ravens | measured |
| Unambiguous total signal | 0 | measured |
| Hits with a source clock (`YYYY-MM-DDTHH:MM`) | 0 | measured |
| Candidates | 42 | measured |
| Eligible quotes | 0 | measured |
| Duplicate candidates | 0 | measured |
| Requests | 14 | measured |
| Request time, sum | 33601 ms | measured |
| Errors | 0 | measured |
| Credits | The client response had no `usage.credits` field | not measured |

Advertised Tavily cost, from the credits page read on 2026-10-21, is 1 credit for basic search. Fourteen basic requests would be 14 credits if that schedule applies. That is an estimate. This run did not read a meter. The research tool's advanced depth is advertised at 2 credits per request and was not used here.

Every candidate was rejected. Counts: `snippet_only` 42, `source_timestamp_missing` 42, `market_ambiguous` 31, `price_not_unambiguous` 26, `home_away_not_explicit` 21, `event_not_identified` 5, `market_not_identified` 5. Most domains were ESPN odds URLs, plus aggregators and news. One domain was `sports.betmgm.com`, and that hit was a team blog, not a two-sided board.

## Comparison with a source page

`GET /sports/slate` has no prices, so there is no stored quote to diff.

One discovered URL was opened: `https://www.espn.com/nfl/odds/_/gameId/401873010`, Patriots at Bears, on 2026-10-21. The heading matches our home and away (Bears home). The extracted body is player props and team totals. No quote clock was visible in that extract. Those numbers were not copied into this repo and were not treated as game moneyline, spread, or total. No second book was opened. No value-level verification of a market quote was possible.

## Probability checks

The deterministic tests already cover American conversion, proportional no-vig, one-sided markets, underround, stale and future-dated quotes, duplicate and conflicting observations, same-contract movement, postponement, and grading. They use synthetic fixtures. Those fixtures are not in `nfl_week7_2026.json` and are not written by the discovery probe. This milestone did not add a forecasting model.

## Proposed gates

These are thresholds for a standing feed. The 2026-10-21 trial met the coverage bars for that one response. Nothing from that response is stored yet, because the configured Supabase project does not have the sports tables.

| Gate | Proposed bar | Today |
|------|----------------|-------|
| Event coverage | All 14 games mapped to the provider's event id, home and away preserved | Met on the 2026-10-21 response. Not stored. |
| Market coverage | Each game has one complete moneyline, one complete spread, and one complete total before a probability is shown | Met at that instant: 378 complete markets. Not stored. |
| Attribution | Every displayed quote has a bookmaker id and a source URL | The quote row has a bookmaker id. It has no source URL. |
| Parsing | Structured fields only. A wrong event or a wrong line is a reject, not a warning that still publishes. | Enforced. The following week's 14 events were rejected. |
| Stale or mis-timed | A quote with no source clock is not shown as current. Retrieval does not refresh it. | Enforced. `captured_at` stays the market `last_update`. |
| Conflicts | Same contract and timestamp with two prices: keep the first, reject the second | Enforced by `observation_key`. |
| Recovery | A failed run does not delete prior snapshots | Enforced. A partial PostgREST write is not rolled back. |
| License | Permission to store snapshots, display them, and show derived no-vig probabilities. No resale of the raw feed. | Posted terms allow storage and derived display. Retention after revocation is not stated. |
| Grading | Archive the pregame probability, the quote ids, and the issuance time before kickoff. Grade only with a later final score. Report sample size and unscored games. No ROI. | Function exists. No score source. |

## Odds API dry run

`uv run python scripts/dry_run_nfl_week7_odds.py` sends at most one request when `THE_ODDS_API_KEY` is set. It writes nothing. On 2026-10-21 one authenticated request returned HTTP 200 in about one second. The feed contained 28 NFL events. Fourteen matched the verified Week 7 schedule. The other fourteen had kickoffs from 2026-10-30 through 2026-11-03 and were counted as `outside_week7`. The matched games produced 756 selections (252 moneyline, 252 spread, 252 total) across nine bookmakers: betmgm, betonlineag, betrivers, betus, bovada, draftkings, fanduel, lowvig, and mybookieag. Every matched selection had a market `last_update`, and all 756 were inside the 30-minute freshness window at request time. 378 markets were complete and eligible for the existing proportional no-vig calculation. The response headers were `x-requests-last: 3`, `x-requests-used: 3`, and `x-requests-remaining: 497`. No snapshot was written.

## Snapshot persistence

A persisted observation is a selection that already passed the dry-run validation: Week 7 event, market `last_update`, mirrored line, complete two-sided market, and a proportional no-vig probability. Rejected selections stay out of `sports_quote_observations`. Their counts are stored on the ingestion-run row.

The identity of a row is the existing `observation_key`: provider, bookmaker, event, market, side, line magnitude, and the provider timestamp. A repeated poll with the same key and the same price is a duplicate and inserts nothing. The same key with a different price is a conflict. The first price remains, and the new price is not written. A different line, or the same line with a later `last_update`, is a new row. Historical rows are not updated.

`captured_at` is the provider market `last_update`. `ingested_at` is the retrieval time of that manual request. The quote row does not carry a schema version or a run id. The run id, status, and rejection counts live on `sports_ingestion_runs`. Presence in `sports_quote_observations` means the selection was eligible at insert time.

One successful command is one snapshot. It is not a closing line and it is not a history. A later manual run adds rows only when the observation key is new. Nothing in this path polls.

The posted terms of The Odds API Pty Ltd, read 2026-10-21, permit storing observations, including indefinitely, and displaying raw odds and derived values when the feed is not the product being sold. They prohibit reselling the raw feed. They do not say what happens to stored rows after the key is revoked or the subscription ends. Do not treat the current key as a license to keep the rows forever after access ends.

### Configuration

`THE_ODDS_API_KEY` is required or the command exits before a request. `SUPABASE_URL` and `SUPABASE_KEY` are required or the command refuses to write. The key used by the backend is the service-role key. The frontend does not open a Supabase client. Process memory is not a fallback.

Apply `db/migrations/002_sports_quotes.sql` and then `db/migrations/003_sports_week_scope.sql` in the Supabase SQL editor. These files have not been applied. The command does not run them. Migration 002 creates the three sports tables and enables row-level security. It does not create a policy. Earlier drafts created `Allow all operations for service role` with `USING (true)` and no `TO` clause, which PostgreSQL applies to `PUBLIC`. Those statements were removed. The service-role key bypasses RLS, so the backend still inserts. `anon` and `authenticated` have no policy and are denied. Migration 002 alone is not enough: the ingest probe also selects `season_year`, `season_type`, `week`, `site`, and `neutral_site`, which migration 003 adds. A missing table or column stops the command with no odds request and no insert.

### Manual ingestion

From the repo root, after the two migrations are applied:

```bash
uv run python scripts/ingest_nfl_week7_odds.py
```

The process prints a JSON report and the database hostname. It does not print the odds key or the Supabase key. Exit 0 means the run status is `succeeded`. Exit 1 means the report status is `partial` or `failed`. A `partial` run can already have inserted rows, so exit 1 is not proof that the database is unchanged. Exit 2 means the odds key is missing. Exit 3 means durable storage is not ready and no odds request was sent. `sports_ingestion_runs.started_at` and `finished_at` are both the retrieval time. The table has no separate completion clock and no `conflict_count` column. Conflicts are objects in `rejections` whose `reason` is `conflicting_observation`.

The report includes the run id, status, matched events, candidate selections, complete eligible markets, rows inserted, duplicates skipped, conflicts rejected, other validation failures, quota headers, storage backend, error text, and whether a partial write was rolled back.

PostgREST inserts one row at a time. The unique constraint on `observation_key` makes a concurrent duplicate a conflict error, which the store reclassifies instead of updating the old price. If a later insert fails for another reason, the command stops. It cannot delete the rows already inserted. `rolled_back` is false in that case. Retrying is safe for the rows that match an existing key and price. Inspect the tables before retrying a conflict or a partial write.

### Operator checklist before a live ingest

Run this in the Supabase SQL editor for `ikiactmchkeuaxceecld.supabase.co`. It only reads. On 2026-10-21 the PostgREST probe used by the ingest command returned `PGRST205` for `public.sports_events`, so the count queries below are for after migrations 002 and 003 have been applied. Do not run the ingest command until the first four queries show the expected objects.

Tables:

```sql
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN (
    'sports_events',
    'sports_quote_observations',
    'sports_ingestion_runs'
  )
ORDER BY table_name;
```

Columns the insert path writes. Migration 003 adds the five week-scope columns on `sports_events`.

```sql
SELECT table_name, column_name, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND (
    (table_name = 'sports_events' AND column_name IN (
      'id', 'sport', 'league', 'home_id', 'home_name', 'away_id', 'away_name',
      'home_provider_ids', 'away_provider_ids', 'start_time', 'status',
      'provider_ids', 'season_year', 'season_type', 'week', 'site',
      'neutral_site', 'updated_at'
    ))
    OR (table_name = 'sports_quote_observations' AND column_name IN (
      'id', 'observation_key', 'event_id', 'market_type', 'side', 'line',
      'bookmaker', 'provider', 'provider_event_id', 'source_format',
      'source_price', 'decimal_odds', 'captured_at', 'ingested_at'
    ))
    OR (table_name = 'sports_ingestion_runs' AND column_name IN (
      'id', 'provider', 'status', 'started_at', 'finished_at',
      'fetched_count', 'accepted_count', 'rejected_count',
      'persisted_count', 'duplicate_count', 'error', 'rejections'
    ))
  )
ORDER BY table_name, column_name;
```

Indexes and constraints, including the unique `observation_key` and `sports_events_week_scope_chk`:

```sql
SELECT tablename, indexname
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename IN (
    'sports_events',
    'sports_quote_observations',
    'sports_ingestion_runs'
  )
ORDER BY tablename, indexname;

SELECT conrelid::regclass AS table_name, conname, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE conrelid IN (
  'public.sports_events'::regclass,
  'public.sports_quote_observations'::regclass,
  'public.sports_ingestion_runs'::regclass
)
ORDER BY 1, 2;
```

Expected indexes include `idx_sports_quotes_contract` and `idx_sports_ingestion_runs_finished`. Expected constraint names include `sports_quotes_line_chk`, `sports_quote_observations_event_id_fkey`, `sports_quote_observations_observation_key_key`, and `sports_events_week_scope_chk`. The unique observation key is `sports_quote_observations_observation_key_key`. `CREATE TABLE IF NOT EXISTS` does not add missing columns to a table that already exists. These queries show the live shape. They do not repair it.

Row-level security and the roles each policy targets. `pg_policies.roles` is the actual target, not the policy name.

```sql
SELECT c.relname AS table_name, c.relrowsecurity AS rls_enabled
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
    'sports_events',
    'sports_quote_observations',
    'sports_ingestion_runs'
  )
ORDER BY c.relname;

SELECT tablename, policyname, roles, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public'
  AND tablename IN (
    'sports_events',
    'sports_quote_observations',
    'sports_ingestion_runs'
  )
ORDER BY tablename, policyname;
```

After both migrations, `relrowsecurity` is true and `pg_policies` returns no rows for these tables. That is the passing result. A policy with `roles = {public}` and `qual = true` is not a pass. The service-role key bypasses RLS. `anon` and `authenticated` are denied.

PostgREST visibility is not the same as these catalog queries. The ingest command proves visibility by selecting these columns with a limit of one. An empty list means the cache can see the table. `PGRST205` means it cannot. Do not start ingestion on that error. If the SQL editor applied the migration and the API still returns `PGRST205`, reload the API schema. This reload does not change rows.

```sql
NOTIFY pgrst, 'reload schema';
```

The probe selects are:

```text
sports_events: id,season_year,season_type,week,site,neutral_site,start_time,status
sports_quote_observations: id,observation_key,event_id,market_type,side,line,bookmaker,provider,source_price,decimal_odds,captured_at,ingested_at
sports_ingestion_runs: id,provider,status,started_at,finished_at,fetched_count,accepted_count,rejected_count,persisted_count,duplicate_count,error,rejections
```

Row counts and the latest run. There is no `conflict_count` column. Count conflicts from `rejections`.

```sql
SELECT
  (SELECT count(*) FROM public.sports_events) AS events,
  (SELECT count(*) FROM public.sports_quote_observations) AS quotes,
  (SELECT count(*) FROM public.sports_ingestion_runs) AS runs;

SELECT id, provider, status, started_at, finished_at,
       fetched_count, accepted_count, rejected_count,
       persisted_count, duplicate_count, error
FROM public.sports_ingestion_runs
ORDER BY finished_at DESC
LIMIT 5;

SELECT id,
       (
         SELECT count(*)
         FROM jsonb_array_elements(rejections) AS item
         WHERE item->>'reason' = 'conflicting_observation'
       ) AS conflicts
FROM public.sports_ingestion_runs
WHERE provider = 'the_odds_api'
ORDER BY finished_at DESC
LIMIT 5;
```

After a live run, compare `persisted_count` with the quote rows for that retrieval time. `captured_at` is the provider market timestamp. `ingested_at` is the retrieval time. A second live request is not an idempotency proof: the feed can change `last_update` or the price between calls. Identical-key duplicates, price conflicts, and new timestamps are covered by `tests/test_odds_persist.py` against an isolated store.

## What remains unverified

- A durable round-trip on the configured Supabase project. Migrations 002 and 003 are files in this repo. They are not applied by the ingest command, and a read of the project may still show the tables missing.
- Retention of stored odds after the API key is revoked.
- Whether an ESPN or book page's visible number was current at a stated time.
- Final scores. As of 2026-10-21 the first Week 7 kickoff is still in the future, and no result was ingested.
- Tavily credit consumption for the 14 requests.
