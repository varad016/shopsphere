import json
import logging
from urllib.parse import quote
from uuid import UUID

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.config import get_settings

logger = logging.getLogger(__name__)

LIST_VERSION_KEY = "catalog:products:version"


def product_detail_key(version: int, product_id: UUID | str) -> str:
    """Return Redis cache key for a versioned single product."""
    return f"catalog:product:v{version}:{product_id}"


def product_list_key(
    version: int,
    limit: int,
    offset: int,
    category: str | None,
    search: str | None,
) -> str:
    """Return Redis cache key for a versioned product list query."""
    cat = quote(category or "", safe="")
    q = quote(search or "", safe="")
    return f"catalog:products:v{version}:limit={limit}:offset={offset}:cat={cat}:q={q}"


async def get_list_version(redis_client: aioredis.Redis) -> int | None:
    """Read current list cache version from Redis; returns None if Redis fails."""
    try:
        raw = await redis_client.get(LIST_VERSION_KEY)
        if raw is None:
            return 1
        return int(raw)
    except (RedisError, ValueError, OSError, TimeoutError) as exc:
        logger.warning("Redis list version read failed", extra={"error": str(exc)})
        return None


async def get_cached_product(
    redis_client: aioredis.Redis,
    version: int | None,
    product_id: UUID,
) -> dict | None:
    """Fetch a cached product dict from Redis, returning None on miss or error."""
    if version is None:
        return None
    try:
        raw = await redis_client.get(product_detail_key(version, product_id))
        if raw is None:
            return None
        return json.loads(raw)
    except (RedisError, json.JSONDecodeError, OSError, TimeoutError) as exc:
        logger.warning(
            "Redis product read failed; falling back to PostgreSQL",
            extra={"product_id": str(product_id), "error": str(exc)},
        )
        return None


async def set_cached_product(
    redis_client: aioredis.Redis,
    version: int | None,
    product_id: UUID,
    payload: dict,
) -> None:
    """Store a product dict in Redis; ignores Redis errors."""
    if version is None:
        return
    ttl = get_settings().product_cache_ttl_seconds
    try:
        await redis_client.setex(
            product_detail_key(version, product_id),
            ttl,
            json.dumps(payload, default=str),
        )
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning(
            "Redis product write failed",
            extra={"product_id": str(product_id), "error": str(exc)},
        )


async def get_cached_product_list(
    redis_client: aioredis.Redis,
    version: int | None,
    limit: int,
    offset: int,
    category: str | None,
    search: str | None,
) -> dict | None:
    """Fetch cached product list response from Redis, returning None on miss or error."""
    if version is None:
        return None
    key = product_list_key(version, limit, offset, category, search)
    try:
        raw = await redis_client.get(key)
        if raw is None:
            return None
        return json.loads(raw)
    except (RedisError, json.JSONDecodeError, OSError, TimeoutError) as exc:
        logger.warning(
            "Redis product list read failed; falling back to PostgreSQL",
            extra={"error": str(exc)},
        )
        return None


async def set_cached_product_list(
    redis_client: aioredis.Redis,
    version: int | None,
    limit: int,
    offset: int,
    category: str | None,
    search: str | None,
    payload: dict,
) -> None:
    """Store a versioned product list response in Redis; ignores Redis errors."""
    if version is None:
        return
    key = product_list_key(version, limit, offset, category, search)
    ttl = get_settings().product_cache_ttl_seconds
    try:
        await redis_client.setex(key, ttl, json.dumps(payload, default=str))
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("Redis product list write failed", extra={"error": str(exc)})


async def invalidate_product_cache(
    redis_client: aioredis.Redis,
    product_id: UUID | None = None,
) -> None:
    """Bump catalog cache version so stale detail and list entries are bypassed."""
    try:
        await redis_client.incr(LIST_VERSION_KEY)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning(
            "Redis cache invalidation failed",
            extra={"product_id": str(product_id) if product_id else None, "error": str(exc)},
        )
