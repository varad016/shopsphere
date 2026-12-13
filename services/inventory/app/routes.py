from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.schemas import (
    OrderActionRequest,
    OrderActionResponse,
    ReserveRequest,
    ReserveResponse,
    StockResponse,
    StockUpsertRequest,
)
from app.security import verify_internal_token
from app.service import (
    commit_reservation,
    get_stock,
    release_reservation,
    reserve_stock,
    upsert_stock,
)

router = APIRouter(
    prefix="/internal/inventory",
    tags=["inventory"],
    dependencies=[Depends(verify_internal_token)],
)


@router.get("/stock/{product_id}", response_model=StockResponse)
async def get_product_stock(
    product_id: UUID,
    session: AsyncSession = Depends(get_db),
) -> StockResponse:
    return await get_stock(session, product_id)


@router.put("/stock/{product_id}", response_model=StockResponse)
async def put_product_stock(
    product_id: UUID,
    payload: StockUpsertRequest,
    session: AsyncSession = Depends(get_db),
) -> StockResponse:
    return await upsert_stock(session, product_id, payload.available)


@router.post("/reserve", response_model=ReserveResponse)
async def post_reserve(
    payload: ReserveRequest,
    session: AsyncSession = Depends(get_db),
) -> ReserveResponse:
    return await reserve_stock(session, payload.order_id, payload.items)


@router.post("/commit", response_model=OrderActionResponse)
async def post_commit(
    payload: OrderActionRequest,
    session: AsyncSession = Depends(get_db),
) -> OrderActionResponse:
    return await commit_reservation(session, payload.order_id)


@router.post("/release", response_model=OrderActionResponse)
async def post_release(
    payload: OrderActionRequest,
    session: AsyncSession = Depends(get_db),
) -> OrderActionResponse:
    return await release_reservation(session, payload.order_id)
