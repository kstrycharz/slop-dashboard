import json
import redis.asyncio as aioredis
from typing import Any, Optional
import os

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")

TTL = {
    "portfolio": 60,
    "espp": 60,
    "movers": 60,
    "news_stocks": 300,
    "news_global": 300,
    "news_cyber": 300,
    "weather": 900,
    "ai_analysis": 600,
    "ai_briefing": 3600,
    "ai_cyber_digest": 1800,
}

_pool: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    global _pool
    if _pool is None:
        _pool = aioredis.from_url(REDIS_URL, decode_responses=True)
    return _pool


async def get(key: str) -> Optional[Any]:
    r = await get_redis()
    val = await r.get(key)
    return json.loads(val) if val else None


async def set(key: str, value: Any, ttl_key: str = None, ttl: int = None) -> None:
    r = await get_redis()
    expire = ttl or TTL.get(ttl_key, 300)
    await r.setex(key, expire, json.dumps(value, default=str))


async def publish(channel: str, data: Any) -> None:
    r = await get_redis()
    await r.publish(channel, json.dumps(data, default=str))
