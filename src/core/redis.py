"""Async Redis client (caching + pub/sub fan-out for the websocket layer)."""

from __future__ import annotations

import redis.asyncio as aioredis

from src.core.config import settings

# Single shared connection pool for the API process.
redis_client: aioredis.Redis = aioredis.from_url(
    settings.redis_url,
    encoding="utf-8",
    decode_responses=True,
)


async def ping_redis() -> bool:
    """Used by the health check."""
    return bool(await redis_client.ping())
