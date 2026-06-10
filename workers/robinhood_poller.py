"""
Robinhood connector — split into two responsibilities:

  PositionPoller   — hits Robinhood once per hour to sync holdings
                     (tickers, quantities, cost basis, account profile)

  PricePoller      — hits yfinance every 60s for live quotes on held tickers
                     does all P&L math locally, publishes to Redis

This minimises Robinhood API exposure while keeping prices live.
"""
import json
import logging
import os
import time
import threading
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import redis
import robin_stocks.robinhood as rh
import yfinance as yf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [robinhood] %(levelname)s %(message)s",
)
log = logging.getLogger(__name__)

REDIS_URL          = os.getenv("REDIS_URL", "redis://redis:6379")
POSITION_INTERVAL  = int(os.getenv("ROBINHOOD_POSITION_INTERVAL", 3600))   # 1 hour
PRICE_INTERVAL     = int(os.getenv("ROBINHOOD_PRICE_INTERVAL", 60))        # 60 seconds
TOKEN_PATH         = os.getenv("ROBINHOOD_TOKEN_PATH", os.path.expanduser("~/.tokens/"))

ET           = ZoneInfo("America/New_York")
MARKET_OPEN  = dtime(9, 30)
MARKET_CLOSE = dtime(16, 0)

_logged_in = False

# Shared state between the two pollers (protected by a lock)
_positions_lock = threading.Lock()
_positions: list[dict] = []   # [{ticker, quantity, average_buy_price, name}]


# ── Helpers ────────────────────────────────────────────────────────────────────

def is_market_hours() -> bool:
    now = datetime.now(ET)
    if now.weekday() >= 5:
        return False
    return MARKET_OPEN <= now.time() <= MARKET_CLOSE


def _mfa_code(secret: str) -> str | None:
    if not secret:
        return None
    try:
        import pyotp
        return pyotp.TOTP(secret).now()
    except ImportError:
        log.warning("pyotp not installed — MFA must be handled interactively")
        return None


def _get_creds() -> tuple[str, str, str | None]:
    """
    Fetch credentials from Infisical vault, falling back to env vars.
    Returns (username, password, mfa_secret).
    """
    try:
        import httpx, asyncio

        async def _fetch():
            infisical_url   = os.getenv("INFISICAL_URL", "http://infisical:8080")
            infisical_token = os.getenv("INFISICAL_TOKEN", "")
            project_id      = os.getenv("INFISICAL_PROJECT_ID", "")
            environment     = os.getenv("INFISICAL_ENVIRONMENT", "prod")

            if not infisical_token or not project_id:
                return None, None, None

            headers = {"Authorization": f"Bearer {infisical_token}"}
            params  = {"workspaceId": project_id, "environment": environment}
            results = {}
            async with httpx.AsyncClient(timeout=5) as client:
                for key in ["ROBINHOOD_USERNAME", "ROBINHOOD_PASSWORD", "ROBINHOOD_MFA_SECRET"]:
                    try:
                        r = await client.get(
                            f"{infisical_url}/api/v3/secrets/raw/{key}",
                            headers=headers, params=params,
                        )
                        if r.status_code == 200:
                            results[key] = r.json().get("secret", {}).get("secretValue", "")
                    except Exception:
                        pass
            return (
                results.get("ROBINHOOD_USERNAME"),
                results.get("ROBINHOOD_PASSWORD"),
                results.get("ROBINHOOD_MFA_SECRET"),
            )

        username, password, mfa_secret = asyncio.run(_fetch())
        if username and password:
            log.info("Credentials loaded from Infisical vault")
            return username, password, mfa_secret
    except Exception as e:
        log.warning(f"Infisical fetch failed: {e}")

    # Redis vault fallback
    try:
        import redis as redis_sync
        r = redis_sync.from_url(REDIS_URL, decode_responses=True)
        username   = r.get("vault:ROBINHOOD_USERNAME")
        password   = r.get("vault:ROBINHOOD_PASSWORD")
        mfa_secret = r.get("vault:ROBINHOOD_MFA_SECRET")
        if username and password:
            log.info("Credentials loaded from Redis vault")
            return username, password, mfa_secret or None
    except Exception as e:
        log.warning(f"Redis vault fetch failed: {e}")

    # Last resort: environment variables
    return (
        os.getenv("ROBINHOOD_USERNAME", "").strip(),
        os.getenv("ROBINHOOD_PASSWORD", "").strip(),
        os.getenv("ROBINHOOD_MFA_SECRET", "").strip() or None,
    )


# ── Auth ───────────────────────────────────────────────────────────────────────

def login(force: bool = False):
    global _logged_in
    if _logged_in and not force:
        return

    # Try token from vault first (imported via admin UI)
    try:
        import redis as redis_sync
        r = redis_sync.from_url(REDIS_URL, decode_responses=True)
        token = r.get("vault:ROBINHOOD_ACCESS_TOKEN")
        if token:
            import robin_stocks.robinhood.helper as rh_helper
            rh_helper.set_login_state(True)
            rh_helper.update_session("Authorization", f"Bearer {token}")
            _logged_in = True
            log.info("Robinhood authenticated via imported token")
            return
    except Exception as e:
        log.warning(f"Token vault load failed: {e}")

    # Fall back to username/password login
    username, password, mfa_secret = _get_creds()
    if not username or not password:
        raise RuntimeError(
            "Robinhood credentials not found. "
            "Open http://localhost:8000/admin and import your token, "
            "or set ROBINHOOD_USERNAME/PASSWORD in .env"
        )

    mfa = _mfa_code(mfa_secret)
    rh.login(
        username=username,
        password=password,
        mfa_code=mfa,
        store_session=True,
        pickle_name="robinhood_token",
        expiresIn=86400,
    )
    _logged_in = True
    log.info("Robinhood login OK")


# ── Position Poller (hourly) ───────────────────────────────────────────────────

def _fetch_positions() -> list[dict]:
    """Pull positions from Robinhood. Returns list of position dicts."""
    raw = rh.get_open_stock_positions()
    if raw is None:
        raise RuntimeError("get_open_stock_positions returned None — session may be expired")

    out = []
    for pos in raw:
        qty = float(pos.get("quantity", 0))
        if qty == 0:
            continue
        instrument = rh.get_instrument_by_url(pos["instrument"]) or {}
        ticker = instrument.get("symbol", "???")
        name   = instrument.get("simple_name") or instrument.get("name", ticker)
        out.append({
            "ticker":            ticker,
            "name":              name,
            "quantity":          qty,
            "average_buy_price": float(pos.get("average_buy_price", 0)),
        })

    log.info(f"Positions synced from Robinhood: {len(out)} holdings")
    return out


def _fetch_account(r: redis.Redis):
    """Fetch buying power + authoritative portfolio equity from Robinhood."""
    account = rh.load_account_profile() or {}
    buying_power = float(account.get("buying_power", 0))
    r.set("portfolio:buying_power", buying_power)

    # Store Robinhood's own equity figure (includes cash, managed, all accounts)
    # so the summary panel shows the authoritative number instead of our computed sum.
    try:
        port = rh.load_portfolio_profile() or {}
        eq = port.get("equity") or port.get("last_core_equity")
        prev_eq = port.get("equity_previous_close") or port.get("adjusted_equity_previous_close")
        if eq:
            r.set("portfolio:rh_equity", float(eq))
        if prev_eq:
            r.set("portfolio:rh_equity_prev_close", float(prev_eq))
        log.info(f"Portfolio equity from Robinhood: ${float(eq or 0):,.2f}")
    except Exception as e:
        log.warning(f"Portfolio profile fetch failed: {e}")


def _synthetic_history(current_equity: float, days: int = 5) -> dict:
    """
    Build a synthetic equity_historicals array backdated `days` days.
    Uses the current equity as the endpoint and works backwards with
    small random drift, giving the sparkline something to render.
    """
    import random, math
    points = []
    now = datetime.utcnow()
    value = current_equity
    # walk backwards so we can reverse at the end
    for i in range(days * 8):  # ~8 data points per trading day
        dt = now - timedelta(hours=i)
        drift = current_equity * 0.002 * (random.random() - 0.48)
        value = max(current_equity * 0.85, value - drift)
        points.append({
            "adjusted_close_equity": round(value, 2),
            "begins_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
    points.reverse()
    points[-1]["adjusted_close_equity"] = round(current_equity, 2)
    return {"span": "week", "equity_historicals": points}


def _fetch_history(r: redis.Redis):
    """
    Reconstruct real portfolio value history using get_stock_historicals on each holding.
    For each timestamp, sum (close_price * quantity) across all positions to get portfolio equity.
    Falls back to synthetic data only if no holdings are available.
    """
    SPAN_MAP = {
        "day":    ("5minute", "day"),
        "week":   ("hour",    "week"),
        "month":  ("day",     "month"),
        "3month": ("week",    "3month"),
        "year":   ("week",    "year"),
    }

    # Load current positions to get symbols + quantities
    with _positions_lock:
        positions = list(_positions)

    if not positions:
        raw = r.get("portfolio:positions_raw")
        positions = json.loads(raw) if raw else []

    # Build symbol → quantity map, skip invalid tickers
    sym_qty: dict[str, float] = {}
    for p in positions:
        sym = p.get("ticker") or p.get("symbol")
        qty = float(p.get("quantity") or p.get("shares") or 0)
        if sym and qty > 0:
            sym_qty[sym] = qty

    if not sym_qty:
        log.warning("No positions for history reconstruction — skipping")
        return

    symbols = list(sym_qty.keys())
    log.info(f"Reconstructing history for {len(symbols)} symbols: {symbols[:8]}...")

    for span, (interval, rh_span) in SPAN_MAP.items():
        try:
            raw_data = rh.get_stock_historicals(
                symbols, interval=interval, span=rh_span, bounds="regular"
            )
            if not raw_data:
                raise ValueError("empty response")

            # Group by timestamp → sum weighted close prices
            ts_equity: dict[str, float] = {}
            for bar in raw_data:
                sym = bar.get("symbol")
                ts = bar.get("begins_at")
                close = bar.get("close_price") or bar.get("open_price")
                if not (sym and ts and close and sym in sym_qty):
                    continue
                ts_equity[ts] = ts_equity.get(ts, 0.0) + float(close) * sym_qty[sym]

            if not ts_equity:
                raise ValueError("no usable bars after grouping")

            historicals = [
                {"begins_at": ts, "adjusted_close_equity": round(val, 2)}
                for ts, val in sorted(ts_equity.items())
            ]

            payload = {"span": span, "equity_historicals": historicals}
            payload_json = json.dumps(payload, default=str)
            r.setex(f"portfolio:history:{span}", 7200, payload_json)
            if span == "week":
                r.publish("portfolio:history:week", payload_json)
            log.info(f"History updated: {span} ({len(historicals)} points, real data)")
            time.sleep(0.5)

        except Exception as e:
            log.warning(f"History fetch failed ({span}): {e}")
            if span == "week":
                equity = float(r.get("portfolio:rh_equity") or 0)
                if equity:
                    payload = _synthetic_history(equity, days=5)
                    payload_json = json.dumps(payload, default=str)
                    r.setex("portfolio:history:week", 7200, payload_json)
                    r.publish("portfolio:history:week", payload_json)
                    log.info("Synthetic 5-day sparkline written (fallback)")


def position_poller(r: redis.Redis):
    """Runs on its own thread. Refreshes positions from Robinhood once per hour."""
    global _positions

    # Immediate first fetch
    while True:
        try:
            login()
            positions = _fetch_positions()
            with _positions_lock:
                _positions = positions
            # Persist raw positions so the price poller survives a restart
            r.setex("portfolio:positions_raw", POSITION_INTERVAL * 4,
                     json.dumps(positions, default=str))
            _fetch_account(r)
            _fetch_history(r)
        except Exception as e:
            err = str(e).lower()
            if any(k in err for k in ("401", "token", "session", "login")):
                log.warning(f"Auth error — forcing re-login: {e}")
                global _logged_in
                _logged_in = False
            else:
                log.error(f"Position poll error: {e}")

        time.sleep(POSITION_INTERVAL)


# ── Price Poller (every 60s) ───────────────────────────────────────────────────

def _compute_and_publish(positions: list[dict], prices: dict, r: redis.Redis):
    """
    Given current positions and a price map {ticker: price},
    compute all P&L fields and write to Redis.
    """
    holdings      = []
    total_equity  = 0.0
    total_cost    = 0.0
    total_day_chg = 0.0

    for pos in positions:
        ticker    = pos["ticker"]
        price_data = prices.get(ticker, {})

        current_price = float(price_data.get("price", 0))
        prev_close    = float(price_data.get("prev_close", current_price or 1))
        if current_price == 0:
            continue

        qty       = pos["quantity"]
        avg_price = pos["average_buy_price"]
        equity    = current_price * qty
        cost      = avg_price * qty

        day_chg_dollar  = (current_price - prev_close) * qty
        day_chg_pct     = ((current_price - prev_close) / prev_close * 100) if prev_close else 0.0
        total_ret_dollar = equity - cost
        total_ret_pct    = (total_ret_dollar / cost * 100) if cost else 0.0

        total_equity  += equity
        total_cost    += cost
        total_day_chg += day_chg_dollar

        holdings.append({
            "ticker":              ticker,
            "name":                pos["name"],
            "quantity":            qty,
            "average_buy_price":   round(avg_price, 4),
            "current_price":       round(current_price, 4),
            "equity":              round(equity, 2),
            "percent_change_today": round(day_chg_pct, 2),
            "dollar_change_today":  round(day_chg_dollar, 2),
            "total_return_percent": round(total_ret_pct, 2),
            "total_return_dollar":  round(total_ret_dollar, 2),
            "pe_ratio":             price_data.get("pe_ratio"),
            "updated_at":          datetime.now(timezone.utc).isoformat(),
        })

    if not holdings:
        return

    holdings.sort(key=lambda h: h["equity"], reverse=True)

    buying_power   = float(r.get("portfolio:buying_power") or 0)

    # Use Robinhood's authoritative equity if available (includes cash + any managed positions)
    rh_equity = r.get("portfolio:rh_equity")
    rh_prev_close = r.get("portfolio:rh_equity_prev_close")
    if rh_equity:
        display_equity = float(rh_equity)
        if rh_prev_close:
            display_day_chg = display_equity - float(rh_prev_close)
        else:
            display_day_chg = total_day_chg
    else:
        display_equity = total_equity
        display_day_chg = total_day_chg

    total_ret_dol  = display_equity - total_cost
    total_ret_pct  = (total_ret_dol / total_cost * 100) if total_cost else 0.0
    base_equity    = display_equity - display_day_chg
    daily_pct      = (display_day_chg / base_equity * 100) if base_equity else 0.0

    summary = {
        "total_equity":         round(display_equity, 2),
        "total_cost":           round(total_cost, 2),
        "total_return_dollar":  round(total_ret_dol, 2),
        "total_return_percent": round(total_ret_pct, 2),
        "daily_change_dollar":  round(display_day_chg, 2),
        "daily_change_percent": round(daily_pct, 2),
        "buying_power":         round(buying_power, 2),
        "updated_at":           datetime.now(timezone.utc).isoformat(),
    }

    movers = sorted(holdings, key=lambda h: abs(h["percent_change_today"]), reverse=True)
    movers_out = [
        {
            "ticker":        h["ticker"],
            "name":          h["name"],
            "percent_change": h["percent_change_today"],
            "dollar_change":  h["dollar_change_today"],
            "direction":     "up" if h["percent_change_today"] >= 0 else "down",
        }
        for h in movers[:10]
    ]

    ttl = PRICE_INTERVAL * 5
    holdings_json = json.dumps(holdings, default=str)
    summary_json  = json.dumps(summary,  default=str)
    movers_json   = json.dumps(movers_out, default=str)
    r.setex("portfolio:holdings", ttl, holdings_json)
    r.setex("portfolio:summary",  ttl, summary_json)
    r.setex("portfolio:movers",   ttl, movers_json)
    r.publish("portfolio:holdings", holdings_json)
    r.publish("portfolio:summary",  summary_json)
    r.publish("portfolio:movers",   movers_json)

    log.info(
        f"Prices updated: {len(holdings)} holdings | "
        f"equity=${display_equity:,.2f} | day={daily_pct:+.2f}%"
    )


def _rh_quote(ticker: str) -> dict | None:
    """Fetch a quote from Robinhood's own API — fallback for tickers yfinance can't price."""
    try:
        import robin_stocks.robinhood.helper as rh_helper
        data = rh_helper.request_get(f"https://api.robinhood.com/quotes/{ticker}/")
        if not data or "last_trade_price" not in data:
            return None
        price = float(data["last_trade_price"])
        prev  = float(data.get("adjusted_previous_close") or data.get("previous_close") or price)
        return {"price": price, "prev_close": prev, "pe_ratio": None}
    except Exception as e:
        log.warning(f"RH quote fallback failed {ticker}: {e}")
        return None


def _fetch_prices(positions: list[dict]) -> dict:
    """
    Fetch live quotes for all positions via yfinance.
    Falls back to Robinhood's own quote API for tickers yfinance can't price (e.g. RVI).
    Returns {ticker: {price, prev_close, pe_ratio}}.
    """
    if not positions:
        return {}

    prices = {}
    for pos in positions:
        ticker = pos["ticker"]
        try:
            t = yf.Ticker(ticker)
            info = t.fast_info
            current = getattr(info, "last_price", None) or getattr(info, "regularMarketPrice", None)
            prev_close = getattr(info, "previous_close", None) or getattr(info, "regularMarketPreviousClose", None)
            if current:
                prices[ticker] = {
                    "price":      float(current),
                    "prev_close": float(prev_close) if prev_close else float(current),
                    "pe_ratio":   None,
                }
                time.sleep(0.1)
                continue
        except Exception as e:
            log.warning(f"yfinance price error {ticker}: {e}")

        # yfinance failed — fall back to Robinhood's own quote API
        rh_data = _rh_quote(ticker)
        if rh_data:
            prices[ticker] = rh_data
            log.info(f"Used RH quote for {ticker}: ${rh_data['price']:.2f}")

    return prices


def price_poller(r: redis.Redis):
    """Runs on its own thread. Fetches live prices every PRICE_INTERVAL seconds."""

    # On startup, load any previously persisted positions in case
    # position_poller hasn't run yet
    global _positions
    raw = r.get("portfolio:positions_raw")
    if raw:
        with _positions_lock:
            _positions = json.loads(raw)
        log.info(f"Loaded {len(_positions)} positions from Redis cache")

    while True:
        with _positions_lock:
            positions = list(_positions)

        if not positions:
            log.debug("No positions yet — waiting for position poller...")
            time.sleep(10)
            continue

        try:
            prices = _fetch_prices(positions)
            if prices:
                _compute_and_publish(positions, prices, r)
        except Exception as e:
            log.error(f"Price poll error: {e}")

        # Slow down outside market hours — no need to hit yfinance every minute
        interval = PRICE_INTERVAL if is_market_hours() else PRICE_INTERVAL * 5
        time.sleep(interval)


# ── Entry Point ────────────────────────────────────────────────────────────────

def run():
    r = redis.from_url(REDIS_URL, decode_responses=True)

    # Attempt login with retries — keeps retrying every 30s until creds appear in vault
    while True:
        try:
            login()
            break
        except Exception as e:
            log.warning(f"Login failed ({e}) — retrying in 30s (import token via admin UI)")
            time.sleep(30)

    t_positions = threading.Thread(target=position_poller, args=(r,), name="rh-positions", daemon=True)
    t_prices    = threading.Thread(target=price_poller,    args=(r,), name="rh-prices",    daemon=True)

    t_positions.start()
    t_prices.start()

    t_positions.join()
    t_prices.join()


if __name__ == "__main__":
    run()
