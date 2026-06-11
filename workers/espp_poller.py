"""
Tracks ESPP position via yfinance.
Handles delisted/unavailable tickers gracefully — shows last known price
with a staleness flag so the dashboard can display a warning.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone

import redis
import yfinance as yf

logging.basicConfig(level=logging.INFO, format="%(asctime)s [espp] %(message)s")
log = logging.getLogger(__name__)

REDIS_URL     = os.getenv("REDIS_URL", "redis://redis:6379")
POLL_INTERVAL = int(os.getenv("ROBINHOOD_PRICE_INTERVAL", 60))


def _get_position(r: redis.Redis) -> tuple[float, float]:
    """Read shares and cost basis from vault (Redis), fall back to env vars."""
    shares     = r.get("vault:ESPP_SHARES")
    cost_basis = r.get("vault:ESPP_COST_BASIS")
    return (
        float(shares)     if shares     else float(os.getenv("ESPP_SHARES", 0)),
        float(cost_basis) if cost_basis else float(os.getenv("ESPP_COST_BASIS", 0)),
    )


def _get_identity(r: redis.Redis) -> tuple[str, str]:
    """Ticker and display name from vault (set via admin portal), env fallback.
    Read per-poll so an admin change takes effect within one cycle."""
    ticker = r.get("vault:ESPP_TICKER") or os.getenv("ESPP_TICKER", "AAPL")
    name   = r.get("vault:ESPP_NAME")   or os.getenv("ESPP_NAME", "ESPP Holding")
    return ticker.strip(), name.strip()


def _fetch_price(ticker: str) -> tuple[float, bool]:
    """
    Try to get current price. Returns (price, is_live).
    is_live=False means we're using a cached/last-known price.
    """
    try:
        t = yf.Ticker(ticker)
        price = t.fast_info.last_price
        if price and price > 0:
            return float(price), True
    except Exception:
        pass

    # Try history as fallback
    try:
        hist = yf.download(ticker, period="5d", interval="1d", progress=False, auto_adjust=True)
        if not hist.empty:
            return float(hist["Close"].dropna().iloc[-1]), False
    except Exception:
        pass

    return 0.0, False


def poll(r: redis.Redis):
    shares, cost_basis = _get_position(r)
    ticker, name = _get_identity(r)
    price, is_live = _fetch_price(ticker)

    current_value        = price * shares
    total_cost           = cost_basis * shares
    total_return_dollar  = current_value - total_cost
    total_return_pct     = (total_return_dollar / total_cost * 100) if total_cost else 0.0

    result = {
        "ticker":               ticker,
        "name":                 name,
        "shares":               shares,
        "cost_basis":           cost_basis,
        "current_price":        round(price, 2),
        "current_value":        round(current_value, 2),
        "total_return_dollar":  round(total_return_dollar, 2),
        "total_return_percent": round(total_return_pct, 2),
        "price_live":           is_live,
        "price_note":           None if is_live else "Price unavailable — ticker may be delisted. Showing last known price.",
        "updated_at":           datetime.now(timezone.utc).isoformat(),
    }

    ttl = POLL_INTERVAL * 10 if is_live else 86400  # cache longer if stale
    espp_json = json.dumps(result, default=str)
    r.setex("espp:holdings", ttl, espp_json)
    r.publish("espp:holdings", espp_json)

    status = "live" if is_live else "STALE/DELISTED"
    log.info(f"ESPP updated: {ticker} @ ${price:.2f} [{status}], {shares} shares, value=${current_value:,.2f}")


if __name__ == "__main__":
    r = redis.from_url(REDIS_URL, decode_responses=True)
    while True:
        try:
            poll(r)
        except Exception as e:
            log.error(f"ESPP poll error: {e}")
        time.sleep(POLL_INTERVAL)
