# Personal Intelligence Dashboard

A self-hosted, fully containerized personal dashboard. Real-time portfolio tracking, news aggregation, weather, and local AI summaries — all running on your own hardware with no cloud dependencies.

Designed to run fullscreen on a kiosk display (LattePanda, smart TV, old laptop). Also has a mobile view for phones.

---

## Quickstart

```bash
git clone <repo-url> dashboard-api
cd dashboard-api

# Linux / macOS
bash scripts/setup.sh

# Windows
build.bat
```

Open **http://localhost:8000/admin** to connect your Robinhood account and configure settings. The dashboard is at **http://localhost:8000**.

> AI models (~3 GB) download in the background on first start. The dashboard loads immediately; AI cards populate once Ollama finishes pulling.

### GPU acceleration (optional)

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

Requires NVIDIA drivers + [nvidia-container-toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html). Without this, Ollama runs on CPU (slower but fully functional).

---

## What's included

| Feature | Source | Update rate |
|---|---|---|
| Portfolio equity & holdings | Robinhood API | Every 60s (prices) / 1h (positions) |
| Daily / lifetime P&L | Robinhood API | Every 60s |
| ESPP position (MOG.B) | yfinance | Every 60s |
| Global news feed | 10+ RSS feeds | Every 5 min |
| Cyber / DIB / AI news | Security RSS feeds | Every 5 min |
| Weather + 7-day forecast | Open-Meteo (no key needed) | Every 15 min |
| AI morning briefing | Ollama phi3:mini | On demand / cached |
| AI portfolio analysis | Ollama phi3:mini | Every 10 min |
| AI news digest | Ollama gemma2:2b | After each news poll |

---

## Services

| Container | Role | Port |
|---|---|---|
| `dashboard-api` | FastAPI + WebSocket server | 8000 |
| `dashboard-workers` | Background data pollers | — |
| `dashboard-redis` | Cache + pub/sub bus | internal |
| `dashboard-ollama` | Local LLM inference | internal |
| `dashboard-vault` | Infisical secret store | 8080 |
| `dashboard-vault-db` | Postgres for vault | internal |

---

## Manual setup (without the setup script)

```bash
cp .env.example .env
```

Edit `.env` — the two required values you must generate yourself:

```bash
# Run each line separately — use different values for each key
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Paste the outputs into `INFISICAL_ENCRYPTION_KEY` and `INFISICAL_AUTH_SECRET` in `.env`.

Then:

```bash
docker compose up -d
```

---

## Admin portal

**http://localhost:8000/admin**

- Connect Robinhood (push MFA or paste a bearer token from devtools)
- Set ESPP share count and cost basis
- Configure weather location by ZIP code (auto-fills lat/lon)
- Set your display name
- Force-regenerate AI summaries
- View live AI generation status
- Connection telemetry (Robinhood API, RSS feeds, Ollama models)

---

## Configuration

All settings are in `.env`. Key options:

```env
# Robinhood
ROBINHOOD_USERNAME=you@example.com
ROBINHOOD_PASSWORD=yourpassword

# Weather — set via admin portal or directly here
WEATHER_LAT=42.7629
WEATHER_LON=-78.7442
WEATHER_LOCATION_NAME=Orchard Park, NY

# AI models
OLLAMA_MODEL=phi3:mini               # general model
OLLAMA_BRIEFING_MODEL=phi3-briefing  # custom briefing model (built on first start)
OLLAMA_JSON_MODEL=gemma2:2b          # structured digest model
OLLAMA_KEEP_ALIVE=30m                # keep models loaded in RAM between requests
DIGEST_MIN_INTERVAL=1800             # min seconds between news digest regenerations

# Poll intervals (seconds)
ROBINHOOD_PRICE_INTERVAL=60
NEWS_POLL_INTERVAL=300
WEATHER_POLL_INTERVAL=900
```

---

## AI models

Three models are used:

| Model | Size | Used for |
|---|---|---|
| `phi3:mini` | 2.3 GB | General reasoning |
| `phi3-briefing` | 2.3 GB | Morning briefing (custom Modelfile) |
| `gemma2:2b` | 1.6 GB | News digests (JSON output) |

`ollama-init` pulls and builds these automatically on first start. Track progress:

```bash
docker compose logs -f ollama-init
```

---

## Useful commands

```bash
# View live logs
docker compose logs -f

# Restart a single service
docker compose restart workers

# Force-rebuild after code changes
docker compose up -d --build api

# Full teardown (keeps volumes/data)
docker compose down

# Full teardown + delete all data
nuke.bat                                           # Windows
docker compose down -v && docker system prune -f   # Linux / macOS
```

---

## Architecture

```
Browser ──WS──▶ FastAPI (api) ──▶ Redis pub/sub ◀── Workers
                                        │
                                    Ollama (AI)
                                    Infisical (secrets)
```

Workers poll external sources (Robinhood, RSS, Open-Meteo, yfinance) and publish to Redis channels. The API subscribes and fans out to all connected WebSocket clients. The frontend receives a full state snapshot on connect, then live updates as data changes — the page never needs a refresh.

Everything that updates a panel flows through one path: **generate → cache in Redis → publish → WebSocket fan-out**. AI digests regenerate a few minutes after fresh news arrives (debounced, with a minimum interval so Ollama isn't hammered), models stay resident in RAM via `OLLAMA_KEEP_ALIVE`, and the browser heartbeats the socket so dropped connections (laptop sleep, phone lock) reconnect automatically.

---

## Project structure

```
api/          FastAPI app, routers, services
workers/      Background pollers (Robinhood, news, weather, ESPP)
frontend/     Dashboard HTML/JS/CSS (served by FastAPI)
modelfiles/   Ollama custom model definitions
scripts/      setup.sh, firewall.sh, rh-login.py
docs/         Development notes
```

See `AGENTS.md` for AI agent details and prompt strategies.

---

## License

MIT — see [LICENSE](LICENSE).
