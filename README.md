# NBA / NFL Market Edge

An automated ATS screener for the NBA (2026–27) and NFL (2026) seasons, paired with a live NBA radar that records a box score and the Kalshi order book on every tick. The screener ranks clubs by flat -110 ATS ROI, including home and away splits. The radar stores bid, ask, volume, and open interest next to the score so a live run can be read against the market.

## Architecture

`pg_cron` posts the radar tick and the two ATS syncs. An uptime monitor reads `GET /health/radar`. FastAPI on Cloud Run pulls ESPN and Kalshi, writes Supabase, and serves the Next.js app on Vercel. The browser never talks to Supabase.

```mermaid
flowchart LR
  cron["pg_cron"] -->|"POST /internal/radar/tick and /internal/sync/*-ats"| api["FastAPI · Cloud Run"]
  monitor["Uptime Monitor"] -->|"GET /health/radar"| api
  espn["ESPN"] --> api
  kalshi["Kalshi public markets"] --> api
  api --> db["Supabase PostgreSQL"]
  next["Next.js · Vercel"] -->|"screener, team page, radar"| api
```

| Surface | What it reads |
|---|---|
| `/` | NBA or NFL ATS quote board. `/?league=nfl` switches leagues. |
| `/team/[abbr]` | Season equity curve, home/away filter, and the game log. |
| `/radar` | Live board, refreshed every 15 seconds, plus 48-hour signals. |

## Key engineering trade-offs

- **30-second polling vs. WebSockets.** The tick is a stateless POST, so Cloud Run can scale to zero and does not hold socket state. A half-minute sample is enough to catch a scoring run and a Kalshi move without a persistent connection.
- **Idempotent UPSERT syncs.** `POST /internal/sync/nba-ats` and `POST /internal/sync/nfl-ats` upsert on `team_abbr` and then drop that league's 30-minute game-log cache. A cron retry or a double fire replaces the same rows and does not serve yesterday's home/away split.
- **Graceful degradation and fail-closed auth.** Internal routes reject a missing or wrong `X-Radar-Secret` and stay closed when `RADAR_SECRET` is unset. The Kalshi read uses a 4-second timeout. A market outage is logged and the tick still writes the ESPN box score. A failed ATS rebuild after a final is logged and does not fail the tick.

## Runbook

Local API and web app, from the repo root:

```bash
uv sync
uv run uvicorn api:app --reload --port 8000
```

```bash
cd research-client
npm ci
API_URL=http://127.0.0.1:8000 npm run dev
```

Tests:

```bash
uv run pytest
cd research-client && npm test && npm run build
```

Supabase: run the files in `db/migrations/` in the SQL editor, in numeric order. `010_team_state_migration.sql` and `010b_kalshi_radar.sql` are both required. The API does not apply SQL. Radar prices stay empty until `010b_kalshi_radar.sql` and `014_radar_snapshot_enrichment.sql` have been applied. Dead-ball alerts need `015_radar_deadball.sql` and `016_radar_alert_tiers.sql`, a service-role `SUPABASE_KEY`, and `TELEGRAM_BOT_TOKEN` plus `TELEGRAM_CHAT_ID`. `TIER_1` (`close_ask >= 60`) is the only Telegram feed. `SUB_60` is logged and silent. Overnight ticks stay idle when nothing is live or within an hour of tip and no final grade is waiting.

Cloud Run, from a built image:

```bash
docker build -t gcr.io/YOUR_PROJECT/research-agent:latest .
docker push gcr.io/YOUR_PROJECT/research-agent:latest
gcloud run deploy research-agent-v2 \
  --image gcr.io/YOUR_PROJECT/research-agent:latest \
  --region us-central1
```

A push to `main` runs tests and a Docker build that is not deployed. Set `RADAR_SECRET` on the service. Point `pg_cron` at `POST /internal/radar/tick`, `POST /internal/sync/nba-ats`, and `POST /internal/sync/nfl-ats` with header `X-Radar-Secret`. Point the uptime monitor at `GET /health/radar`: `200` with `"status": "ok"` means a tick landed within five minutes. `200` with `"status": "idle"` means the last write is older than that and no game is live or within an hour of tip. `500` with `"status": "stale"` means a game is active and the tape has gone quiet.

The same service still hosts `POST /research` behind `X-Research-Key`. The live radar uses `services/nba/kalshi_client.py`. The older order-book collector in `services/kalshi/client.py` is a separate library and is not on the tick path.
