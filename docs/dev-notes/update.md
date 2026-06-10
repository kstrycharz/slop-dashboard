# Dashboard Update Log
_Agent session — 2026-06-07_

---

## 1. Ollama Custom Model & Briefing Pipeline

### Modelfile (`modelfiles/phi3-briefing.Modelfile`)
- Custom model extending `phi3:mini` with `temperature 0.15`, `top_p 0.9`, `num_ctx 4096`, `num_predict 1024`
- System prompt defines BriefBot persona for financial briefings

### `ollama-init` service (`docker-compose.yml`)
- One-shot container that pulls `phi3:mini` + `gemma2:2b` and creates the `phi3-briefing` modelfile on stack boot
- Healthcheck on `ollama` service uses `["CMD", "ollama", "list"]` (curl not available in the image)
- `api` and `workers` depend on `ollama` being healthy before starting

### Model roles
| Model | Task | Why |
|---|---|---|
| `phi3-briefing` | Morning briefing prose | Fine-tuned persona, low temp |
| `gemma2:2b` + `format:json` | Portfolio analysis, cyber digest, global digest | Better structured JSON output than phi3 |

---

## 2. AI Services (`api/services/ollama.py`)

### Security boundary
The model **never calls Robinhood**. Data flows: `Workers → Redis → build_briefing_snapshot() → model`.

### `build_briefing_snapshot()`
Pre-computes key signals before passing to model so it only needs to slot-fill:
- `top_winner` / `top_loser` — biggest day % gain/loss from holdings
- `top_holdings` — top 3 by equity value
- `watch_headlines` — 3 stock + 3 global + 2 cyber headlines curated
- `weather` — condition + temp only

### `stream_briefing(snapshot)`
Async generator using Ollama's `stream: True` API — yields tokens as they arrive for live streaming to the browser.

### `global_digest(articles)` _(new)_
Calls `gemma2:2b` with top 10 global RSS articles, returns `{"digest": "1-2 sentence summary"}`.

### `cyber_digest(articles)`
Calls `gemma2:2b` with top 10 cyber articles, returns `{"digest": "...", "items": [{headline, tags, priority}]}`.
- Tags whitelist: `cmmc, ai, dib, threat, policy, breach`
- Priority words (`high/medium/low`) filtered out of display

### `_strip_code_fences(text)`
Strips ` ```json ``` ` wrappers that small models add despite instructions.

### Briefing system prompt
Strict 2-sentence template with named slot variables (`top_winner`, `top_loser`, `watch_headlines`). Guards against hallucination: if `portfolio_summary` is empty → returns static fallback message, never invents data.

---

## 3. AI Router (`api/routers/ai.py`)

### `GET /ai/briefing/stream` (SSE)
- Checks Redis cache first — cached result streams as one chunk (instant)
- If no cache: builds snapshot, streams Ollama tokens via SSE (`text/event-stream`)
- Guards: if no portfolio data → returns placeholder, never calls model
- On completion: caches result + broadcasts via WebSocket to all connected clients

### `GET /ai/briefing`
- Cache-first; same data guard

### `GET /ai/global-digest` _(new)_
- Cache-first; generates from `news:global` Redis key; broadcasts via WS on completion

### `GET /ai/cyber-digest`
- Cache-first; also writes to `ai:cyber` key (in addition to `ai:cyber_digest`) for WS push map

---

## 4. WebSocket Architecture (`api/services/websocket.py`)

### Converted from notification → full data push
**Before:** workers published small notification objects → browser re-fetched data via HTTP  
**After:** workers publish full JSON payloads → WS fans them out directly → no HTTP polling

### `PUSH_KEYS` map
```python
{
  "portfolio:summary":      "portfolio:summary",
  "portfolio:holdings":     "portfolio:holdings",
  "portfolio:movers":       "portfolio:movers",
  "portfolio:history:week": "portfolio:history",   # key rename
  "espp:holdings":          "espp:holdings",
  "news:global":            "news:global",
  "news:cyber":             "news:cyber",
  "weather:current":        "weather:current",
  "ai:briefing":            "ai:briefing",
  "ai:cyber":               "ai:cyber",
  "ai:global":              "ai:global",
  "ai:portfolio_analysis":  "ai:portfolio",
}
```

### Initial state push on connect
When a WebSocket client connects, the server immediately reads all `PUSH_KEYS` from Redis and sends each as `{channel, data}` — no HTTP fetch needed for initial page load.

### AI digest scheduling (`schedule:ai_digest` channel)
After each news poll, the worker publishes `{after_seconds: 3600}` to `schedule:ai_digest`. The WS listener:
1. Cancels any existing pending digest tasks
2. Schedules `_run_global_digest(3600)` + `_run_cyber_digest(3600)`
3. After 1 hour: reads current articles from Redis, calls model, caches, broadcasts

This ensures AI summaries are generated **1 hour after** the news poll (so feeds are fully populated) rather than immediately.

---

## 5. Workers

### `workers/news_poller.py`
- **Poll interval:** `NEWS_POLL_INTERVAL` env var, default changed **300s → 7200s (2 hours)**
- **Stale article purge:** `is_fresh()` drops articles older than `NEWS_MAX_AGE_HOURS` (default 48h) on every poll
- **TTL:** `POLL_INTERVAL * 3` = 6 hours (articles survive until next cycle + buffer)
- **AI schedule signal:** publishes `schedule:ai_digest {after_seconds: 3600}` after each successful poll
- **Full payload publish:** `r.publish("news:global", global_json)` + `r.publish("news:cyber", cyber_json)` so WS fans out immediately

### `workers/robinhood_poller.py`
- Publishes full payload on each key: `portfolio:summary`, `portfolio:holdings`, `portfolio:movers`, `portfolio:history:week`
- Login wrapped in retry loop (30s) so a bearer token imported via admin UI is picked up without container restart
- `_synthetic_history()` — generates fake 5-day sparkline when Robinhood historical API returns 404

### `workers/weather_poller.py`
- Publishes `weather:current` full payload

### `workers/espp_poller.py`
- Publishes `espp:holdings` full payload

---

## 6. Frontend

### `js/api.js` — pure WebSocket, no HTTP polling
- **Removed:** `pullAll()`, `setInterval`, `fetchJSON` for data endpoints, `refreshGroup`, news TTL logic
- **Added:** `connectWS()` with exponential backoff reconnect (2s → 30s max)
- On WS `onmessage`: `setState(channel, data)` + `emit(channel, data)` directly
- 5-second timeout: if no data arrives → falls back to mock mode
- Mock mode unchanged (price wiggle, weather drift)
- `API.http` exposed for SSE URL construction

### `js/panels.js`

#### `P.briefingStream()`
- Opens `EventSource` to `/ai/briefing/stream`
- Animated blinking cursor (`▋`) while generating
- Animated dots in meta span (`phi3-briefing · generating...`)
- Tokens append in real time as Ollama streams them
- Handles cached (full text in one shot) and streaming (token by token)
- On error: graceful fallback; if partial text received, displays it

#### `P.briefing()`
- Handles nested `{briefing: {briefing: "...", model, generated_at}}` or flat structure
- Formats model name + time in meta span

#### `P.aiSummaryGlobal()`
- Reads `ai:global` state (AI-generated digest) instead of raw headlines

#### `P.aiSummaryCyber()`
- Reads `ai:cyber.digest` field

#### `P.aiSummaryWeather()`
- Reads `weather:current` state, formats temp + condition + 2-day forecast

#### `P.cyber()`
- Always renders from full `news:cyber` list (20 articles) for scrolling — never the 5-item AI digest
- AI tags overlaid by matching headline prefix against digest items
- Tag whitelist enforced: `cmmc, ai, dib, threat, policy, breach` only — priority words filtered
- `a.headline` fallback for AI digest items (field differs from raw news `a.title`)
- `<div class="pri">` HIGH/MEDIUM/LOW column removed entirely

### `js/main.js`
- `Panels.briefingStream()` called on boot (before `API.boot()`) for immediate streaming
- Progress bars activated on boot, deactivated when respective AI data arrives:
  - `ai:global` → hide amber global progress bar
  - `ai:cyber` → hide cyan cyber progress bar
- Channel map updated for `ai:global`

### Dashboard layout changes

#### Top bar (`#briefing`)
- **Before:** 4-card grid (Morning Briefing, Global Feed, Cyber, Weather)
- **After:** 2-card grid `3fr 1fr` (Briefing + Weather only)
- Label: "Morning Briefing" → "Briefing"

#### Global Feed column
- AI summary card (`ai:global`) sits **above** the article panel
- Panel: `flex:3` (≈75% height), AI card: `flex:1` (≈25%)
- Amber progress bar inside AI card, hides when `ai:global` arrives

#### Cyber DIB AI column
- AI summary card (`ai:cyber`) sits **above** the article panel
- Panel: `flex:3`, AI card: `flex:1`
- Cyan progress bar inside AI card, hides when `ai:cyber` arrives

#### `styles.css`
- `.gen-cursor` — amber blinking block cursor for streaming briefing
- `.panel-progress` + `@keyframes prog-slide` — indeterminate shimmer bar
- `.panel-progress--cyber` — cyan variant
- `.ai-card-body { word-break: break-word }` — text wraps instead of ellipsis-truncating

---

## 7. Admin Page (`frontend/admin.html` + `api/routers/admin.py`)

### New "AI Summaries" section
Purple section in admin UI with **Force Regenerate All AI Summaries** button.

### `POST /admin/ai/regenerate`
- Deletes Redis keys: `ai:briefing`, `ai:cyber`, `ai:global`, `ai:portfolio_analysis`, `ai:cyber_digest`
- Calls `_schedule_digest(delay=0)` — runs both digest tasks immediately against current Redis articles
- Returns `{ok, keys_cleared}`

---

## 8. Data & Timing Summary

```
T+0:00   news_poller polls all RSS feeds
           → drops articles older than 48h
           → writes news:global (60 articles) + news:cyber (40 articles)
           → pushes via WS → browser article panels update live
           → publishes schedule:ai_digest {after_seconds: 3600}

T+1:00   AI digest tasks wake up
           → global_digest(): gemma2:2b summarizes news:global
           → cyber_digest():  gemma2:2b summarizes news:cyber
           → caches ai:global + ai:cyber (TTL 2h)
           → broadcasts via WS → AI summary cards update, no page refresh

T+2:00   news_poller polls again → cycle repeats

On connect  Server immediately pushes all current Redis keys to new WS client
On demand   Admin "Force Regenerate" runs digests with 0-second delay
```

---

## 10. Admin Telemetry Panel (`frontend/admin.html` + `api/routers/admin.py`)

### New "Connection Telemetry" section (top of admin page)
Three live connection checks with LED indicators, on-demand button, and 1-hour auto-refresh countdown.

### `GET /admin/telemetry/robinhood`
- Reads stored Bearer token from vault (`ROBINHOOD_ACCESS_TOKEN`) with pickle fallback (`~/.tokens/robinhoodrobinhood_token.pickle`)
- Makes a live `GET /accounts/` call to `api.robinhood.com` with the token
- Returns `{ok, detail}` on 200 or `{ok: false, error}` on 401/network failure

### `GET /admin/telemetry/rss`
- Probes 5 representative feeds: Reuters, AP, Bleeping Computer, CISA Alerts, Yahoo Finance
- 8-second timeout per feed, follows redirects
- Returns `{ok, feeds: [{name, ok, status|error}]}`

### `GET /admin/telemetry/ai`
- Deduplicates `OLLAMA_MODEL`, `OLLAMA_BRIEFING_MODEL`, `OLLAMA_JSON_MODEL` (typically 3 models)
- Sends `"Say hello in exactly one sentence."` to each via `/api/chat` with 30s timeout, temp 0.1, num_predict 64
- Returns `{ok, models: [{model, ok, response|error}]}`

### Frontend behavior
- Runs immediately on page load and every 3600 seconds (countdown shown in section header)
- "Run Tests" button for on-demand check
- Per-feed and per-model sub-rows with individual LED indicators
- AI sub-rows show model name + actual response text in italics

---

## 9. Key Env Vars

| Variable | Default | Purpose |
|---|---|---|
| `NEWS_POLL_INTERVAL` | `7200` | Seconds between RSS polls (2 hours) |
| `NEWS_MAX_AGE_HOURS` | `48` | Drop articles older than this |
| `OLLAMA_BRIEFING_MODEL` | `phi3-briefing` | Prose briefing model |
| `OLLAMA_JSON_MODEL` | `gemma2:2b` | Structured JSON model |
| `OLLAMA_HOST` | `http://ollama:11434` | Ollama service URL |
| `ROBINHOOD_PRICE_INTERVAL` | `60` | Seconds between yfinance price updates |
| `ROBINHOOD_POSITION_INTERVAL` | `3600` | Seconds between full Robinhood position syncs |
