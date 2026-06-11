"""
WebSocket fan-out.

Workers and routers publish JSON payloads to Redis; the listener here
broadcasts them to every connected client. On connect, each client gets a
full snapshot of all cached state so the page renders instantly and never
needs a refresh.
"""
import asyncio
import json
import logging
import os
from typing import Optional, Set

from fastapi import WebSocket

from services import cache

log = logging.getLogger(__name__)

# Maps Redis key -> frontend channel name
PUSH_KEYS: dict[str, str] = {
    "portfolio:summary":      "portfolio:summary",
    "portfolio:holdings":     "portfolio:holdings",
    "portfolio:movers":       "portfolio:movers",
    "portfolio:history:week": "portfolio:history",
    "espp:holdings":          "espp:holdings",
    "news:global":            "news:global",
    "news:cyber":             "news:cyber",
    "truth:posts":            "truth:posts",
    "weather:current":        "weather:current",
    "ai:briefing":            "ai:briefing",
    "ai:cyber":               "ai:cyber",
    "ai:global":              "ai:global",
    "ai:portfolio_analysis":  "ai:portfolio",
}

# Generic broadcast channel — anything published here as {"channel","data"}
# is fanned out verbatim (used for ai:clear and other control messages).
BROADCAST_CHANNEL = "ws:broadcast"

# Debounce for digest generation after a news poll. The poller may request a
# longer delay, but we clamp it so digests are never postponed indefinitely.
DIGEST_DEBOUNCE = int(os.getenv("DIGEST_DEBOUNCE", "180"))

active_connections: Set[WebSocket] = set()

_digest_task: Optional[asyncio.Task] = None


async def connect(ws: WebSocket):
    await ws.accept()
    active_connections.add(ws)
    await _send_initial_state(ws)


async def _send_initial_state(ws: WebSocket):
    """One MGET for the full snapshot instead of a round-trip per key."""
    try:
        r = await cache.get_redis()
        keys = list(PUSH_KEYS.keys())
        values = await r.mget(keys)
        for redis_key, val in zip(keys, values):
            if not val:
                continue
            try:
                await ws.send_json({"channel": PUSH_KEYS[redis_key], "data": json.loads(val)})
            except Exception:
                return  # client went away mid-snapshot
    except Exception as e:
        log.warning("initial state send failed: %s", e)


def disconnect(ws: WebSocket):
    active_connections.discard(ws)


async def broadcast(data: dict):
    """Send to clients connected to THIS process."""
    dead = set()
    for ws in active_connections:
        try:
            await ws.send_json(data)
        except Exception:
            dead.add(ws)
    active_connections.difference_update(dead)


async def broadcast_global(channel: str, data):
    """Publish through Redis so every API process fans out to its clients."""
    await cache.publish(BROADCAST_CHANNEL, {"channel": channel, "data": data})


async def _run_digests_after(delay: int):
    from services import digests
    try:
        await asyncio.sleep(delay)
        await digests.refresh_news_digests(force=True)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        log.error("scheduled digest refresh failed: %s", e)


def schedule_digests(delay: int):
    """Debounced: a new news poll resets the timer, but the clamp guarantees
    digests still regenerate shortly after news settles."""
    global _digest_task
    delay = min(delay, DIGEST_DEBOUNCE)
    if _digest_task and not _digest_task.done():
        _digest_task.cancel()
    _digest_task = asyncio.create_task(_run_digests_after(delay))
    log.info("AI digest refresh scheduled in %ds", delay)


async def redis_listener():
    """Subscribe to all data keys + control channels and fan out to clients."""
    while True:
        try:
            r = await cache.get_redis()
            pubsub = r.pubsub()
            all_channels = list(PUSH_KEYS.keys()) + ["schedule:ai_digest", BROADCAST_CHANNEL]
            await pubsub.subscribe(*all_channels)
            log.info("Redis listener subscribed to %d channels", len(all_channels))

            async for message in pubsub.listen():
                if message["type"] != "message":
                    continue

                redis_key = message["channel"]

                if redis_key == "schedule:ai_digest":
                    try:
                        payload = json.loads(message["data"])
                        delay = int(payload.get("after_seconds", DIGEST_DEBOUNCE))
                    except Exception:
                        delay = DIGEST_DEBOUNCE
                    schedule_digests(delay)
                    continue

                try:
                    data = json.loads(message["data"])
                except Exception as e:
                    log.warning("bad payload on %s: %s", redis_key, e)
                    continue

                if redis_key == BROADCAST_CHANNEL:
                    # already shaped as {"channel": ..., "data": ...}
                    await broadcast(data)
                else:
                    await broadcast({"channel": PUSH_KEYS.get(redis_key, redis_key), "data": data})

        except asyncio.CancelledError:
            return
        except Exception as e:
            log.error("redis listener dropped (%s) — reconnecting in 3s", e)
            await asyncio.sleep(3)
