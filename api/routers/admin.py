"""
Admin endpoints — credential management and Robinhood login flow.
Not exposed in public API docs.
"""
import os
import time
import pickle
import logging
import threading
import requests as req_lib
import robin_stocks.robinhood.helper as _rh_helper
import robin_stocks.robinhood.authentication as _rh_auth
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from services import vault, cache

log = logging.getLogger(__name__)

FRONTEND_DIR = os.getenv("FRONTEND_DIR", "/frontend")
RH_OAUTH_URL = "https://api.robinhood.com/oauth2/token/"
RH_CLIENT_ID = "c82SH0WZOsabOXGP2sxqcj34FxkvfnWRZBKlBjFS"
RH_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "Accept": "application/json",
    "User-Agent": "Robinhood/823 (iPhone; iOS 16.0; Scale/2.00)",
    "X-Robinhood-API-Version": "1.431.4",
}

router = APIRouter(prefix="/admin", include_in_schema=False)

_login_state: dict = {"status": "idle", "error": None}
_pending: dict = {}   # holds device_token + payload between step 1 and step 2


def _generate_device_token() -> str:
    from robin_stocks.robinhood.authentication import generate_device_token
    return generate_device_token()


def _save_token(data: dict, device_token: str):
    """Persist token to ~/.tokens/ so robin-stocks workers can reuse it."""
    home_dir = os.path.expanduser("~")
    data_dir = os.path.join(home_dir, ".tokens")
    os.makedirs(data_dir, exist_ok=True)
    pickle_path = os.path.join(data_dir, "robinhoodrobinhood_token.pickle")
    with open(pickle_path, "wb") as f:
        pickle.dump({
            "token_type":    data["token_type"],
            "access_token":  data["access_token"],
            "refresh_token": data["refresh_token"],
            "device_token":  device_token,
        }, f)
    log.info(f"Token saved to {pickle_path}")


def _apply_token_to_robin_stocks(data: dict):
    """Set the Authorization header in the robin_stocks session."""
    try:
        import robin_stocks.robinhood.helper as rh_helper
        rh_helper.set_login_state(True)
        rh_helper.update_session(
            "Authorization",
            f"{data['token_type']} {data['access_token']}"
        )
        log.info("Token applied to robin_stocks session")
    except Exception as e:
        log.warning(f"Could not apply token to robin_stocks: {e}")


def _do_initial_login(username: str, password: str):
    """Step 1: POST credentials — triggers push notification to phone."""
    global _login_state, _pending
    try:
        _do_initial_login_inner(username, password)
    except Exception as e:
        import traceback
        log.error(f"Unhandled error in _do_initial_login: {e}\n{traceback.format_exc()}")
        _login_state["status"] = "error"
        _login_state["error"] = str(e)

def _do_initial_login_inner(username: str, password: str):

    device_token = _generate_device_token()
    payload = {
        "client_id":      RH_CLIENT_ID,
        "expires_in":     86400,
        "grant_type":     "password",
        "password":       password,
        "scope":          "internal",
        "username":       username,
        "challenge_type": "sms",
        "device_token":   device_token,
    }

    try:
        data = _rh_helper.request_post(RH_OAUTH_URL, payload)
        print(f"[RH] initial login response: {data}", flush=True)
    except Exception as e:
        print(f"[RH] network error: {e}", flush=True)
        _login_state["status"] = "error"
        _login_state["error"] = f"Network error: {e}"
        return

    if "access_token" in data:
        # No MFA needed — already logged in
        _save_token(data, device_token)
        _apply_token_to_robin_stocks(data)
        _login_state["status"] = "success"
        return

    if "verification_workflow" in data:
        workflow_id = data["verification_workflow"]["id"]
        log.info(f"Push MFA initiated — workflow_id={workflow_id}")
        _pending["device_token"] = device_token
        _pending["payload"] = payload
        _pending["workflow_id"] = workflow_id
        _login_state["status"] = "waiting_mfa"
        return

    if "challenge" in data:
        # Old SMS challenge flow (fallback)
        challenge_id = data["challenge"]["id"]
        log.info(f"SMS challenge — id={challenge_id}")
        _pending["device_token"] = device_token
        _pending["payload"] = payload
        _pending["challenge_id"] = challenge_id
        _login_state["status"] = "waiting_mfa"
        return

    if "mfa_required" in data:
        _login_state["status"] = "error"
        _login_state["error"] = "TOTP MFA detected — set ROBINHOOD_MFA_SECRET in .env"
        return

    # Unexpected response
    _login_state["status"] = "error"
    _login_state["error"] = str(data)


def _do_complete_login():
    """Step 2: Called after user approves push — retries token request."""
    global _login_state
    try:
        _do_complete_login_inner()
    except Exception as e:
        import traceback
        log.error(f"Unhandled error in _do_complete_login: {e}\n{traceback.format_exc()}")
        _login_state["status"] = "error"
        _login_state["error"] = str(e)

def _do_complete_login_inner():

    payload = _pending.get("payload")
    device_token = _pending.get("device_token")
    workflow_id = _pending.get("workflow_id")

    if not payload:
        _login_state["status"] = "error"
        _login_state["error"] = "No pending login — start login first"
        return

    # Poll until Robinhood registers the push approval — retry every 5s for up to 2 min
    for attempt in range(24):
        time.sleep(5)
        try:
            data = _rh_helper.request_post(RH_OAUTH_URL, payload)
            print(f"[RH] complete attempt {attempt+1}: {data}", flush=True)
        except Exception as e:
            _login_state["status"] = "error"
            _login_state["error"] = f"Network error: {e}"
            return

        if "access_token" in data:
            _save_token(data, device_token)
            _apply_token_to_robin_stocks(data)
            _login_state["status"] = "success"
            print("[RH] Login complete!", flush=True)
            return

        if "verification_workflow" in data:
            status = data["verification_workflow"].get("workflow_status", "")
            print(f"[RH] still pending: {status}", flush=True)
            continue  # keep polling

        # Any other response (error, bad credentials, etc.) — stop
        _login_state["status"] = "error"
        _login_state["error"] = str(data)
        return

    _login_state["status"] = "error"
    _login_state["error"] = "Timed out waiting for push approval — try again"


# ── Models ─────────────────────────────────────────────────────────────────────

class RobinhoodCreds(BaseModel):
    username: str
    password: str

class TokenImport(BaseModel):
    token: str

class ESPPConfig(BaseModel):
    # All fields optional — omitted fields are left untouched in the vault,
    # so partial API updates can't silently zero out existing values.
    shares: float | None = None
    cost_basis: float | None = None
    ticker: str = ""
    name: str = ""

class ManagedConfig(BaseModel):
    current_value: float
    cost_basis: float

class UserConfig(BaseModel):
    display_name: str = ""
    weather_location: str = ""
    weather_lat: str = ""
    weather_lon: str = ""

class MoverSlidesConfig(BaseModel):
    top_mover:     bool = True
    top_winner:    bool = True
    top_loser_pct: bool = True
    top_loser_dol: bool = False
    most_equity:   bool = True
    most_ret_pct:  bool = True
    most_ret_dol:  bool = False

_MOVER_DEFAULTS = {
    "top_mover": True, "top_winner": True, "top_loser_pct": True,
    "top_loser_dol": False, "most_equity": True, "most_ret_pct": True, "most_ret_dol": False,
}


# ── Vault status ───────────────────────────────────────────────────────────────

@router.get("/vault/status")
async def vault_status():
    return await vault.health()


@router.get("/config")
async def get_config():
    try:
        import json as _json
        username       = await vault.get("ROBINHOOD_USERNAME")
        espp_shares    = await vault.get("ESPP_SHARES")
        espp_cost      = await vault.get("ESPP_COST_BASIS")
        espp_ticker    = await vault.get("ESPP_TICKER") or os.getenv("ESPP_TICKER", "")
        espp_name      = await vault.get("ESPP_NAME") or os.getenv("ESPP_NAME", "")
        managed_value  = await vault.get("MANAGED_CURRENT_VALUE")
        managed_cost   = await vault.get("MANAGED_COST_BASIS")
        display_name   = await vault.get("DISPLAY_NAME") or os.getenv("DISPLAY_NAME") or "Operator"
        wx_location    = await vault.get("WEATHER_LOCATION_NAME") or ""
        wx_lat         = await vault.get("WEATHER_LAT") or ""
        wx_lon         = await vault.get("WEATHER_LON") or ""
        r = await cache.get_redis()
        mover_raw      = await r.get("config:mover_slides")
        mover_slides   = _json.loads(mover_raw) if mover_raw else _MOVER_DEFAULTS
        return {
            "rh_username":      username,
            "espp_shares":      espp_shares,
            "espp_cost":        espp_cost,
            "espp_ticker":      espp_ticker,
            "espp_name":        espp_name,
            "managed_value":    managed_value,
            "managed_cost":     managed_cost,
            "display_name":     display_name,
            "weather_location": wx_location,
            "weather_lat":      wx_lat,
            "weather_lon":      wx_lon,
            "mover_slides":     mover_slides,
        }
    except Exception:
        return {}


@router.post("/config/mover-slides")
async def save_mover_slides(config: MoverSlidesConfig):
    import json as _json
    r = await cache.get_redis()
    await r.set("config:mover_slides", _json.dumps(config.model_dump()))
    return {"ok": True}


# ── Robinhood login flow ───────────────────────────────────────────────────────

@router.post("/robinhood/login/start")
async def start_login(creds: RobinhoodCreds):
    """Save creds and kick off login — triggers push notification to phone."""
    global _login_state, _pending

    if not creds.username or not creds.password:
        raise HTTPException(400, "Username and password required")

    await vault.set("ROBINHOOD_USERNAME", creds.username)
    await vault.set("ROBINHOOD_PASSWORD", creds.password)

    _login_state = {"status": "starting", "error": None}
    _pending = {}

    t = threading.Thread(target=_do_initial_login, args=(creds.username, creds.password), daemon=True)
    t.start()

    return {"status": "starting"}


@router.post("/robinhood/login/approved")
async def push_approved():
    """Called after user approves push in the Robinhood app."""
    if _login_state.get("status") != "waiting_mfa":
        raise HTTPException(400, "No push approval pending")

    _login_state["status"] = "completing"
    t = threading.Thread(target=_do_complete_login, daemon=True)
    t.start()
    return {"status": "completing"}


@router.post("/robinhood/token")
async def import_token(body: TokenImport):
    """Directly import a Bearer token copied from browser devtools."""
    token = body.token.strip().removeprefix("Bearer").strip()
    if not token:
        raise HTTPException(400, "Token required")
    try:
        # Apply to robin_stocks session immediately
        _rh_helper.set_login_state(True)
        _rh_helper.update_session("Authorization", f"Bearer {token}")
        # Save to vault and pickle so workers pick it up
        await vault.set("ROBINHOOD_ACCESS_TOKEN", token)
        _save_token({"token_type": "Bearer", "access_token": token, "refresh_token": ""}, "imported")
        log.info("Robinhood token imported from browser")
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))

@router.get("/robinhood/login/status")
async def login_status():
    return _login_state


# ── ESPP config ────────────────────────────────────────────────────────────────

@router.post("/credentials/espp")
async def save_espp(config: ESPPConfig):
    try:
        if config.shares is not None:
            await vault.set("ESPP_SHARES", str(config.shares))
        if config.cost_basis is not None:
            await vault.set("ESPP_COST_BASIS", str(config.cost_basis))
        if config.ticker.strip():
            await vault.set("ESPP_TICKER", config.ticker.strip().upper())
        if config.name.strip():
            await vault.set("ESPP_NAME", config.name.strip())
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/credentials/managed")
async def save_managed(config: ManagedConfig):
    try:
        await vault.set("MANAGED_CURRENT_VALUE", str(config.current_value))
        await vault.set("MANAGED_COST_BASIS", str(config.cost_basis))
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/config/user")
async def save_user_config(config: UserConfig):
    """Save display name and weather location settings."""
    try:
        if config.display_name:
            await vault.set("DISPLAY_NAME", config.display_name)
        if config.weather_location:
            await vault.set("WEATHER_LOCATION_NAME", config.weather_location)
        if config.weather_lat:
            await vault.set("WEATHER_LAT", config.weather_lat)
        if config.weather_lon:
            await vault.set("WEATHER_LON", config.weather_lon)
        # Write weather config to Redis so the poller picks it up immediately
        r = await cache.get_redis()
        import json as _json
        wx_cfg = {}
        if config.weather_lat:  wx_cfg["lat"] = config.weather_lat
        if config.weather_lon:  wx_cfg["lon"] = config.weather_lon
        if config.weather_location: wx_cfg["location"] = config.weather_location
        if wx_cfg:
            await r.set("config:weather", _json.dumps(wx_cfg))
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


# ── Actions ────────────────────────────────────────────────────────────────────

@router.post("/sync/robinhood")
async def force_sync():
    r = await cache.get_redis()
    await r.publish("worker:commands", '{"cmd": "sync_positions"}')
    return {"ok": True}


@router.post("/ai/regenerate")
async def regenerate_ai():
    """Delete cached AI summaries, broadcast clear to all clients, then trigger fresh generation."""
    import asyncio
    from services import digests, websocket as ws_service
    r = await cache.get_redis()
    keys = ["ai:briefing", "ai:cyber", "ai:global", "ai:portfolio_analysis", "ai:cyber_digest"]
    deleted = await r.delete(*keys)
    # Immediately tell all connected clients to clear their AI cards
    await ws_service.broadcast_global("ai:clear", {})

    async def _regen_all():
        import logging
        log = logging.getLogger(__name__)
        try:
            # Briefing is NOT regenerated here — the ai:clear broadcast makes
            # every client restart its SSE stream, which regenerates and
            # republishes the briefing (and the lock prevents duplicates).
            await digests.refresh_news_digests(force=True)
            await digests.generate_portfolio(force=True)
            log.info("AI regeneration complete")
        except Exception as e:
            log.error(f"AI regeneration failed: {e}")

    asyncio.create_task(_regen_all())
    return {"ok": True, "keys_cleared": deleted}


@router.delete("/vault/clear")
async def clear_vault():
    try:
        await vault.clear_all()
        return {"ok": True}
    except Exception as e:
        raise HTTPException(500, str(e))


# ── Telemetry ──────────────────────────────────────────────────────────────────

@router.get("/telemetry/digests")
async def telemetry_digests():
    """Return cache status and metadata for all AI digest keys."""
    r = await cache.get_redis()

    AI_KEYS = [
        ("ai:briefing",          "Morning Briefing",  "phi3-briefing"),
        ("ai:global",            "Global Feed",       "gemma2:2b"),
        ("ai:cyber",             "Cyber DIB",         "gemma2:2b"),
        ("ai:portfolio_analysis","Portfolio Analysis","gemma2:2b"),
    ]

    results = []
    for redis_key, label, default_model in AI_KEYS:
        ttl = await r.ttl(redis_key)
        raw = await r.get(redis_key)
        if raw:
            try:
                data = __import__("json").loads(raw)
                generated_at = data.get("generated_at") if isinstance(data, dict) else None
                model = (data.get("model") if isinstance(data, dict) else None) or default_model
            except Exception:
                generated_at = None
                model = default_model
            results.append({
                "key": redis_key,
                "label": label,
                "cached": True,
                "ttl_seconds": ttl,
                "generated_at": generated_at,
                "model": model,
            })
        else:
            results.append({
                "key": redis_key,
                "label": label,
                "cached": False,
                "ttl_seconds": 0,
                "generated_at": None,
                "model": default_model,
            })

    return {"digests": results}


@router.get("/telemetry/robinhood")
async def telemetry_robinhood():
    """Check whether a Robinhood token is stored and if the API responds."""
    import httpx as _httpx
    token = await vault.get("ROBINHOOD_ACCESS_TOKEN")
    if not token:
        # Also check pickle file as fallback
        import pickle as _pickle
        try:
            pickle_path = os.path.join(os.path.expanduser("~"), ".tokens", "robinhoodrobinhood_token.pickle")
            with open(pickle_path, "rb") as f:
                data = _pickle.load(f)
                token = data.get("access_token")
        except Exception:
            pass

    if not token:
        return {"ok": False, "error": "No token stored — connect Robinhood first"}

    try:
        async with _httpx.AsyncClient(timeout=8) as client:
            r = await client.get(
                "https://api.robinhood.com/accounts/",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "User-Agent": "Robinhood/823 (iPhone; iOS 16.0; Scale/2.00)",
                },
            )
            if r.status_code == 200:
                return {"ok": True, "detail": "API responded 200 — token valid"}
            elif r.status_code == 401:
                return {"ok": False, "error": "Token expired or revoked (401)"}
            else:
                return {"ok": False, "error": f"Unexpected status {r.status_code}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


_RSS_PROBE_FEEDS = [
    ("NPR Top News",     "https://feeds.npr.org/1001/rss.xml"),
    ("The Guardian",     "https://www.theguardian.com/world/rss"),
    ("Bleeping Computer","https://www.bleepingcomputer.com/feed/"),
    ("CISA Alerts",      "https://www.cisa.gov/uscert/ncas/alerts.xml"),
    ("MarketWatch",      "https://feeds.marketwatch.com/marketwatch/topstories/"),
]

_RSS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; DashboardRSSProbe/1.0; +http://localhost)"
}

@router.get("/telemetry/rss")
async def telemetry_rss():
    """Probe a sample of RSS feeds and return per-feed reachability."""
    import httpx as _httpx
    results = []
    async with _httpx.AsyncClient(timeout=8, follow_redirects=True) as client:
        for name, url in _RSS_PROBE_FEEDS:
            try:
                r = await client.get(url, headers=_RSS_HEADERS)
                ok = r.status_code < 400
                results.append({"name": name, "ok": ok, "status": r.status_code})
            except Exception as e:
                results.append({"name": name, "ok": False, "error": str(e)})
    all_ok = all(f["ok"] for f in results)
    return {"ok": all_ok, "feeds": results}


@router.get("/telemetry/ai")
async def telemetry_ai():
    """Send a hello-world prompt to each configured local model and return responses."""
    import httpx as _httpx
    from services.ollama import OLLAMA_HOST, OLLAMA_MODEL, OLLAMA_BRIEFING_MODEL, OLLAMA_JSON_MODEL

    models_to_test = list(dict.fromkeys([OLLAMA_MODEL, OLLAMA_BRIEFING_MODEL, OLLAMA_JSON_MODEL]))
    results = []

    for model in models_to_test:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "Say hello in exactly one sentence."}],
            "stream": False,
            "options": {"temperature": 0.1, "num_predict": 64},
        }
        try:
            async with _httpx.AsyncClient(timeout=30) as client:
                r = await client.post(f"{OLLAMA_HOST}/api/chat", json=payload)
                r.raise_for_status()
                response = r.json()["message"]["content"].strip()
                results.append({"model": model, "ok": True, "response": response})
        except Exception as e:
            results.append({"model": model, "ok": False, "error": str(e)})

    all_ok = all(m["ok"] for m in results)
    return {"ok": all_ok, "models": results}
