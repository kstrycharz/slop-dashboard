"""
Unified AI generation pipeline.

Single source of truth used by the HTTP routers (on-demand), the Redis
schedule listener (after news polls), and the admin regenerate action.

Every result follows the same pipeline:
    generate -> stamp model/generated_at -> cache in Redis -> publish to Redis

The pub/sub listener fans published payloads out to every connected
WebSocket client, so updates reach all browsers without a refresh — no
matter which process generated them. A Redis lock per digest prevents
duplicate concurrent generations (e.g. two browsers triggering the same
on-demand analysis).
"""
import asyncio
import logging
import os
from datetime import datetime, timezone

from services import cache, ollama

log = logging.getLogger(__name__)

# Don't regenerate a digest that is younger than this (scheduler path only;
# admin force-regenerate bypasses it by deleting the cache first).
DIGEST_MIN_INTERVAL = int(os.getenv("DIGEST_MIN_INTERVAL", "1800"))

_LOCK_TTL = 300  # seconds — generation must finish within this window


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _acquire_lock(name: str) -> bool:
    r = await cache.get_redis()
    return bool(await r.set(f"lock:{name}", "1", nx=True, ex=_LOCK_TTL))


async def _release_lock(name: str):
    r = await cache.get_redis()
    try:
        await r.delete(f"lock:{name}")
    except Exception:
        pass


def _age_seconds(cached: dict | None) -> float:
    if not cached or not isinstance(cached, dict) or not cached.get("generated_at"):
        return float("inf")
    try:
        gen = datetime.fromisoformat(cached["generated_at"])
        return (datetime.now(timezone.utc) - gen).total_seconds()
    except Exception:
        return float("inf")


async def _finalize(redis_key: str, result: dict, model: str, ttl: int, alias_keys: tuple = ()):
    """Stamp, cache, and publish — the one true broadcast path."""
    result["model"] = model
    result["generated_at"] = _now()
    await cache.set(redis_key, result, ttl=ttl)
    for alias in alias_keys:
        await cache.set(alias, result, ttl=ttl)
    await cache.publish(redis_key, result)
    return result


# ── Global news digest ──────────────────────────────────────────────────────

async def generate_global(force: bool = False) -> dict | None:
    cached = await cache.get("ai:global")
    if cached and not force:
        return cached
    if force and _age_seconds(cached) < DIGEST_MIN_INTERVAL:
        log.info("ai:global is fresh (%.0fs old), skipping regenerate", _age_seconds(cached))
        return cached

    articles = await cache.get("news:global")
    if not articles:
        log.warning("ai:global — news:global empty, skipping")
        return None

    if not await _acquire_lock("ai:global"):
        log.info("ai:global generation already in progress")
        return cached
    try:
        log.info("Generating global AI digest from %d articles…", len(articles))
        result = await ollama.global_digest(articles)
        return await _finalize("ai:global", result, ollama.OLLAMA_JSON_MODEL, ttl=7200)
    finally:
        await _release_lock("ai:global")


# ── Cyber / DIB digest ──────────────────────────────────────────────────────

async def generate_cyber(force: bool = False) -> dict | None:
    cached = await cache.get("ai:cyber")
    if cached and not force:
        return cached
    if force and _age_seconds(cached) < DIGEST_MIN_INTERVAL:
        log.info("ai:cyber is fresh (%.0fs old), skipping regenerate", _age_seconds(cached))
        return cached

    articles = await cache.get("news:cyber")
    if not articles:
        log.warning("ai:cyber — news:cyber empty, skipping")
        return None

    if not await _acquire_lock("ai:cyber"):
        log.info("ai:cyber generation already in progress")
        return cached
    try:
        log.info("Generating cyber AI digest from %d articles…", len(articles))
        result = await ollama.cyber_digest(articles)
        # ai:cyber_digest kept as alias — admin telemetry reads it
        return await _finalize("ai:cyber", result, ollama.OLLAMA_JSON_MODEL, ttl=7200,
                               alias_keys=("ai:cyber_digest",))
    finally:
        await _release_lock("ai:cyber")


# ── Portfolio analysis ──────────────────────────────────────────────────────

async def generate_portfolio(force: bool = False) -> dict | None:
    cached = await cache.get("ai:portfolio_analysis")
    if cached and not force:
        return cached

    holdings = await cache.get("portfolio:holdings")
    if not holdings:
        return None
    movers = await cache.get("portfolio:movers")
    news_stocks = await cache.get("news:stocks")
    news_global = await cache.get("news:global")

    tickers = {h.get("ticker", "").upper() for h in (holdings or [])}
    stock_headlines = [a["title"] for a in (news_stocks or [])[:15]]

    # Finance-tagged global headlines that mention a held ticker or finance keywords
    finance_headlines = []
    for a in (news_global or []):
        tags = a.get("tags") or []
        text = (a.get("title", "") + " " + (a.get("summary") or "")).upper()
        if "finance" in tags or any(t in text for t in tickers if t):
            finance_headlines.append(a["title"])
        if len(finance_headlines) >= 10:
            break

    if not await _acquire_lock("ai:portfolio"):
        log.info("ai:portfolio generation already in progress")
        return cached
    try:
        result = await ollama.analyze_portfolio(
            holdings=holdings or [],
            movers=movers or [],
            stock_headlines=stock_headlines,
            finance_headlines=finance_headlines,
        )
        ttl = cache.TTL.get("ai_analysis", 600)
        return await _finalize("ai:portfolio_analysis", result, ollama.OLLAMA_BRIEFING_MODEL, ttl=ttl)
    finally:
        await _release_lock("ai:portfolio")


# ── Briefing (non-streaming path — admin regenerate / GET /ai/briefing) ─────

async def generate_briefing(force: bool = False) -> dict | None:
    cached = await cache.get("ai:briefing")
    if cached and not force:
        return cached

    summary = await cache.get("portfolio:summary")
    holdings = await cache.get("portfolio:holdings")
    if not summary or not holdings:
        log.info("briefing: no portfolio data yet, skipping")
        return None

    snapshot = ollama.build_briefing_snapshot(
        summary=summary,
        holdings=holdings,
        movers=await cache.get("portfolio:movers"),
        news_stocks=await cache.get("news:stocks"),
        news_global=await cache.get("news:global"),
        news_cyber=await cache.get("news:cyber"),
        weather=await cache.get("weather:current"),
    )

    if not await _acquire_lock("ai:briefing"):
        log.info("ai:briefing generation already in progress")
        return cached
    try:
        text = await ollama.generate_briefing(snapshot)
        ttl = cache.TTL.get("ai_briefing", 3600)
        return await _finalize("ai:briefing", {"briefing": text}, ollama.OLLAMA_BRIEFING_MODEL, ttl=ttl)
    finally:
        await _release_lock("ai:briefing")


# ── Scheduler entry point ───────────────────────────────────────────────────

async def refresh_news_digests(force: bool = False):
    """Regenerate both news digests sequentially (Ollama runs one at a time)."""
    try:
        await generate_global(force=force)
    except Exception as e:
        log.error("global digest refresh failed: %s", e)
    try:
        await generate_cyber(force=force)
    except Exception as e:
        log.error("cyber digest refresh failed: %s", e)
