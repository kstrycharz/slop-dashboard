# AGENTS.md — Guide for AI Coding Agents

This file tells an AI coding agent (Claude Code, Codex, Cursor, etc.) everything it needs to understand this codebase and make changes safely. Humans are welcome too.

## What this is

A self-hosted personal intelligence dashboard: FastAPI backend + background pollers + Redis pub/sub + local Ollama AI + a vanilla-JS frontend designed for a 1920×1080 kiosk display (with a separate mobile page). Everything runs in Docker.

## Build & run

```bash
# Full stack (CPU)
docker compose up -d --build

# With NVIDIA GPU for Ollama
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build

# Logs
docker compose logs -f api workers
```

- First run: copy `.env.example` → `.env` (see README for the two required Infisical keys).
- Dashboard: http://localhost:8000 · Admin: /admin · Mobile: /mobile · API docs: /docs
- There is **no frontend build step** — `frontend/` is static files served by FastAPI. There are no automated tests; verify changes by running the stack (or open `frontend/Dashboard.html` via any static server — with no API it falls back to mock data after ~5s, badge shows "Demo Feed").

## Architecture — the one data flow that matters

```
worker (workers/*.py)
  └─ r.setex("<key>", ttl, json)      # cache for initial-state snapshot
  └─ r.publish("<key>", json)         # push to live clients
        └─ api/services/websocket.py  redis_listener
              └─ PUSH_KEYS maps redis key → frontend channel
                    └─ broadcast to every WebSocket client
                          └─ frontend js/api.js  API.on(channel, fn)
                                └─ js/panels.js renderer paints the panel
```

On WebSocket connect, `_send_initial_state` MGETs every key in `PUSH_KEYS` and sends a full snapshot — so a freshly loaded page renders instantly without waiting for the next poll.

AI digests are different: ALL AI generation goes through `api/services/digests.py` (generate → stamp → cache → `cache.publish`). Never call `ws_service.broadcast()` directly from a router — use `cache.publish` for data, `ws_service.broadcast_global` for control messages (e.g. `ai:clear`).

## File map

```
api/main.py                 FastAPI app, lifespan (Ollama warmup, redis listener)
api/routers/                ai.py, news.py, portfolio.py, espp.py, admin.py
api/services/websocket.py   PUSH_KEYS registry, WS fan-out, digest scheduler
api/services/digests.py     all AI digest generation paths
api/services/ollama.py      pooled Ollama client (Semaphore(1) — serialized)
api/services/cache.py       redis helpers (get/publish)
api/services/vault.py       secret resolution (Infisical → redis → env)
workers/main.py             thread launcher — every poller registers here
workers/*_poller.py         robinhood, news, weather, espp, truth (one file each)
frontend/Dashboard.html     kiosk layout (4 columns of panels)
frontend/mobile.html        mobile layout (separate page, auto-redirect)
frontend/js/api.js          WS client, mock fallback, API.inject()
frontend/js/panels.js       all panel renderers (window.Panels)
frontend/js/main.js         desktop boot: channel→renderer map, carousel, autoscroll init
frontend/js/mobile.js       mobile boot (overrides window.Carousel)
frontend/js/autoscroll.js   looping scroll engine (content duplicated 2×)
frontend/js/format.js       F.* formatters (etTime, usd, pct, esc, ago)
frontend/js/mock-data.js    demo-mode data (window.MOCK)
modelfiles/                 custom Ollama Modelfiles
docs/ai-models.md           the local AI/LLM agent layer (models, prompts, plans)
```

## Recipe: add a new dashboard tile

Follow the existing pattern end-to-end (the Truth Social tile is a good reference):

1. **Worker** — new `workers/<name>_poller.py` with a `poll(r)` function: fetch, normalize to a JSON list/dict, `r.setex("<key>", ttl, json)` + `r.publish("<key>", json)`. Register a thread in `workers/main.py`.
2. **Push key** — add `"<key>": "<channel>"` to `PUSH_KEYS` in `api/services/websocket.py` (covers both live fan-out and the initial snapshot).
3. **Panel markup** — add a `.panel` block in `frontend/Dashboard.html` with a `news-scroll`/`news-track` pair if it's a feed.
4. **Renderer** — add `P.<name>` to `frontend/js/panels.js`; guard for missing elements (mobile loads panels.js too). Duplicate the HTML (`html + html`) if the panel auto-scrolls, then `AutoScroll.refresh('<name>')`.
5. **Wiring** — in `frontend/js/main.js`: add the channel to the `map`, `AutoScroll.initVertical(...)`, and the recompute list.
6. **Mock** — add demo data to `frontend/js/mock-data.js` and seed it in `seedMock()` in `js/api.js` so demo mode isn't blank.

## Conventions & gotchas (hard-won — do not relearn these)

- **Timestamps:** always `datetime.now(timezone.utc).isoformat()`. Bare ISO strings without tz are parsed as *local* time by JS `new Date()` and display wrong.
- **Cache-busting:** every `<script src="js/x.js?v=N">` in `Dashboard.html` AND `mobile.html` must be bumped to `N+1` whenever any JS file changes — the kiosk browser caches aggressively.
- **Single uvicorn worker:** the API must run `--workers 1`. WS connections, the redis listener, and the digest scheduler are per-process; two workers split broadcasts and double Ollama load.
- **HTTP fetches that update panels** must route through `API.inject(channel, data)` — plain fetch responses are otherwise dropped and the panel never updates.
- **AutoScroll** requires track content duplicated 2× (3× for the ticker); the engine translates by half the track height. Keep media inside scrolled tracks at fixed heights so async image loads don't shift the metrics.
- **Ticker matching** in news_poller uses `\b` word boundaries (`AMD` must not match "AMENDED").
- **Yahoo Finance** requires a Mozilla User-Agent or it 429s. **Truth Social's API** Cloudflare-blocks Python TLS fingerprints — that's why the truth poller scrapes the trumpstruth.org RSS mirror instead.
- **Mobile swiper math:** track is `width:400%`, slides `25%`, translate by `idx * 25%` — translate % must match slide width %, not 100%.
- **Minimal diffs:** when changing UI, touch only what the task needs. Don't reflow fonts/padding/layout that already work.
- **Never commit secrets.** `.env` is gitignored; keep it that way. Personal/deployment-specific values (names, locations, tickers, server addresses) belong in `.env`, never in tracked defaults.

## Deployment

The author deploys by pushing to a bare git repo on the target server; a `post-receive` hook checks out the tree and runs `docker compose up -d --build` (with the GPU override file if the host has one). Server-specific files (`.env`, deploy scripts) are untracked. If you change backend code, the api/workers images rebuild on deploy; frontend-only changes still need the version-bump from the gotchas list.

## Verification checklist before declaring a change done

1. `docker compose up -d --build` succeeds and `curl localhost:8000/health` returns ok.
2. The dashboard page renders the change (live data, or demo mode if APIs are unavailable).
3. No errors in the browser console or `docker compose logs api workers`.
4. If you touched JS: cache versions bumped in both HTML files.
5. If you added a data source: key present in Redis (`docker exec dashboard-redis redis-cli GET <key>`) and in `PUSH_KEYS`.
