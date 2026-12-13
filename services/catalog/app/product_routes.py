import logging
from uuid import UUID

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Product, User, utc_now
from app.product_cache import (
    get_cached_product,
    get_cached_product_list,
    get_list_version,
    invalidate_product_cache,
    set_cached_product,
    set_cached_product_list,
)
from app.redis_client import get_redis
from app.schemas import (
    ProductCreateRequest,
    ProductListResponse,
    ProductOut,
    ProductUpdateRequest,
)
from app.security import require_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/products", tags=["products"])


def _product_to_out(product: Product) -> ProductOut:
    return ProductOut(
        id=product.id,
        sku=product.sku,
        name=product.name,
        description=product.description,
        price_cents=product.price_cents,
        currency=product.currency,
        category=product.category,
        image_url=product.image_url,
        active=product.active,
        created_at=product.created_at,
        updated_at=product.updated_at,
    )


@router.get("", response_model=ProductListResponse)
async def list_products(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> ProductListResponse:
    cache_version = await get_list_version(redis_client)
    cached = await get_cached_product_list(
        redis_client, cache_version, limit, offset, category, search
    )
    if cached is not None:
        return ProductListResponse.model_validate(cached)

    filters = [Product.active.is_(True)]
    if category:
        filters.append(Product.category == category)
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                Product.name.ilike(pattern),
                Product.description.ilike(pattern),
                Product.sku.ilike(pattern),
            )
        )

    total_stmt = select(func.count()).select_from(Product).where(*filters)
    total = int((await session.execute(total_stmt)).scalar_one())

    items_stmt = (
        select(Product)
        .where(*filters)
        .order_by(Product.created_at.asc(), Product.sku.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(items_stmt)).scalars().all()
    response = ProductListResponse(
        items=[_product_to_out(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
    await set_cached_product_list(
        redis_client,
        cache_version,
        limit,
        offset,
        category,
        search,
        response.model_dump(mode="json"),
    )
    return response


@router.get("/{product_id}", response_model=ProductOut)
async def get_product(
    product_id: UUID,
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> ProductOut:
    cache_version = await get_list_version(redis_client)
    cached = await get_cached_product(redis_client, cache_version, product_id)
    if cached is not None:
        return ProductOut.model_validate(cached)

    product = (
        await session.execute(
            select(Product).where(Product.id == product_id, Product.active.is_(True))
        )
    ).scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    out = _product_to_out(product)
    await set_cached_product(
        redis_client,
        cache_version,
        product_id,
        out.model_dump(mode="json"),
    )
    return out


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreateRequest,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> ProductOut:
    product = Product(
        sku=payload.sku.strip(),
        name=payload.name.strip(),
        description=payload.description,
        price_cents=payload.price_cents,
        currency=payload.currency.upper(),
        category=payload.category.strip(),
        image_url=payload.image_url.strip(),
        active=True,
    )
    try:
        session.add(product)
        await session.commit()
        await session.refresh(product)
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Product with this SKU already exists",
        ) from exc

    await invalidate_product_cache(redis_client, product_id=product.id)
    logger.info("Product created", extra={"product_id": str(product.id), "sku": product.sku})
    return _product_to_out(product)


@router.put("/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: UUID,
    payload: ProductUpdateRequest,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> ProductOut:
    product = (
        await session.execute(
            select(Product).where(Product.id == product_id).with_for_update()
        )
    ).scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    if payload.name is not None:
        product.name = payload.name.strip()
    if payload.description is not None:
        product.description = payload.description
    if payload.price_cents is not None:
        product.price_cents = payload.price_cents
    if payload.currency is not None:
        product.currency = payload.currency.upper()
    if payload.category is not None:
        product.category = payload.category.strip()
    if payload.image_url is not None:
        product.image_url = payload.image_url.strip()
    if payload.active is not None:
        product.active = payload.active
    product.updated_at = utc_now()
    await session.commit()
    await session.refresh(product)

    await invalidate_product_cache(redis_client, product_id=product.id)
    logger.info("Product updated", extra={"product_id": str(product.id)})
    return _product_to_out(product)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(
    product_id: UUID,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_db),
    redis_client: aioredis.Redis = Depends(get_redis),
) -> Response:
    product = (
        await session.execute(
            select(Product).where(Product.id == product_id).with_for_update()
        )
    ).scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    product.active = False
    product.updated_at = utc_now()
    await session.commit()

    await invalidate_product_cache(redis_client, product_id=product_id)
    logger.info("Product soft-deleted", extra={"product_id": str(product_id)})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
