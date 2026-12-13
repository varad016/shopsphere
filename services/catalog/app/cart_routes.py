import logging
from uuid import UUID

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Response, status
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import Product, User
from app.redis_client import get_redis
from app.schemas import (
    CartItemAddRequest,
    CartItemOut,
    CartItemUpdateRequest,
    CartResponse,
)
from app.security import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/cart", tags=["cart"])


def cart_key(user_id: UUID) -> str:
    """Return Redis Hash key for a user's shopping cart."""
    return f"cart:{user_id}"


async def _ensure_active_product(session: AsyncSession, product_id: UUID) -> Product:
    product = (
        await session.execute(
            select(Product).where(Product.id == product_id, Product.active.is_(True))
        )
    ).scalar_one_or_none()
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )
    return product


async def _build_cart_response(
    user_id: UUID,
    session: AsyncSession,
    redis_client: aioredis.Redis,
) -> CartResponse:
    key = cart_key(user_id)
    try:
        async with redis_client.pipeline(transaction=False) as pipe:
            pipe.hgetall(key)
            pipe.ttl(key)
            raw_map, ttl = await pipe.execute()
    except (RedisError, OSError, TimeoutError) as exc:
        logger.error("Redis cart read failed", extra={"error": str(exc)})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cart store temporarily unavailable",
        ) from exc

    if not raw_map:
        return CartResponse(user_id=user_id, items=[], total_cents=0, ttl_seconds=0)

    quantities: dict[UUID, int] = {}
    for pid_str, qty_str in raw_map.items():
        try:
            qty = int(qty_str)
            if qty > 0:
                quantities[UUID(pid_str)] = qty
        except ValueError:
            continue

    if not quantities:
        return CartResponse(user_id=user_id, items=[], total_cents=0, ttl_seconds=max(int(ttl), 0))

    products = (
        await session.execute(
            select(Product)
            .where(Product.id.in_(list(quantities.keys())), Product.active.is_(True))
            .order_by(Product.sku.asc())
        )
    ).scalars().all()

    items: list[CartItemOut] = []
    total_cents = 0
    for product in products:
        qty = quantities[product.id]
        line_total = product.price_cents * qty
        total_cents += line_total
        items.append(
            CartItemOut(
                product_id=product.id,
                name=product.name,
                price_cents=product.price_cents,
                currency=product.currency,
                quantity=qty,
                line_total_cents=line_total,
            )
        )

    return CartResponse(
        user_id=user_id,
        items=items,
        total_cents=total_cents,
        ttl_seconds=max(int(ttl), 0),
    )


@router.get("", response_model=CartResponse)
async def get_cart(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> CartResponse:
    return await _build_cart_response(current_user.id, session, redis_client)


@router.post("/items", response_model=CartResponse)
async def add_cart_item(
    payload: CartItemAddRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> CartResponse:
    await _ensure_active_product(session, payload.product_id)

    key = cart_key(current_user.id)
    ttl = get_settings().cart_ttl_seconds
    try:
        async with redis_client.pipeline(transaction=True) as pipe:
            pipe.hincrby(key, str(payload.product_id), payload.quantity)
            pipe.expire(key, ttl)
            await pipe.execute()
    except (RedisError, OSError, TimeoutError) as exc:
        logger.error("Redis cart add failed", extra={"error": str(exc)})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cart store temporarily unavailable",
        ) from exc

    return await _build_cart_response(current_user.id, session, redis_client)


@router.put("/items/{product_id}", response_model=CartResponse)
async def update_cart_item(
    product_id: UUID,
    payload: CartItemUpdateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> CartResponse:
    key = cart_key(current_user.id)
    ttl = get_settings().cart_ttl_seconds

    if payload.quantity > 0:
        await _ensure_active_product(session, product_id)

    try:
        if payload.quantity == 0:
            await redis_client.hdel(key, str(product_id))
            if await redis_client.hlen(key) > 0:
                await redis_client.expire(key, ttl)
        else:
            async with redis_client.pipeline(transaction=True) as pipe:
                pipe.hset(key, str(product_id), payload.quantity)
                pipe.expire(key, ttl)
                await pipe.execute()
    except (RedisError, OSError, TimeoutError) as exc:
        logger.error("Redis cart update failed", extra={"error": str(exc)})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cart store temporarily unavailable",
        ) from exc

    return await _build_cart_response(current_user.id, session, redis_client)


@router.delete("/items/{product_id}", response_model=CartResponse)
async def remove_cart_item(
    product_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> CartResponse:
    key = cart_key(current_user.id)
    ttl = get_settings().cart_ttl_seconds
    try:
        await redis_client.hdel(key, str(product_id))
        if await redis_client.hlen(key) > 0:
            await redis_client.expire(key, ttl)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.error("Redis cart delete item failed", extra={"error": str(exc)})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cart store temporarily unavailable",
        ) from exc

    return await _build_cart_response(current_user.id, session, redis_client)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_cart(
    current_user: User = Depends(get_current_user),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> Response:
    key = cart_key(current_user.id)
    try:
        await redis_client.delete(key)
    except (RedisError, OSError, TimeoutError) as exc:
        logger.error("Redis cart clear failed", extra={"error": str(exc)})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cart store temporarily unavailable",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
