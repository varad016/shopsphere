from functools import lru_cache

import redis.asyncio as aioredis

from app.config import get_settings


@lru_cache(maxsize=1)
def get_redis_client() -> aioredis.Redis:
    """Create and cache async Redis client supporting redis:// and rediss://."""
    settings = get_settings()
    return aioredis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
    )


async def get_redis() -> aioredis.Redis:
    """FastAPI dependency returning the Redis client."""
    return get_redis_client()


async def check_redis_ready() -> bool:
    """Verify Redis connectivity for readiness probes."""
    try:
        client = get_redis_client()
        return bool(await client.ping())
    except Exception:
        return False


async def close_redis() -> None:
    """Close Redis connection pool on shutdown."""
    if get_redis_client.cache_info().currsize > 0:
        client = get_redis_client()
        await client.aclose()
        get_redis_client.cache_clear()
