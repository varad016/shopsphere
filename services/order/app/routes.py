from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import ServiceHttpClient
from app.config import get_settings
from app.db import get_db
from app.models import Order
from app.saga import execute_checkout_saga, order_to_out
from app.schemas import CreateOrderRequest, OrderListResponse, OrderOut
from app.security import AuthenticatedUser, get_current_user
from app.sqs import SqsPublisher

router = APIRouter(prefix="/api/orders", tags=["orders"])


def get_service_client(request: Request) -> ServiceHttpClient:
    return request.app.state.service_client


def get_sqs_publisher(request: Request) -> SqsPublisher:
    return request.app.state.sqs_publisher


@router.post("", response_model=OrderOut)
async def create_order(
    payload: CreateOrderRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
    service_client: ServiceHttpClient = Depends(get_service_client),
    sqs_publisher: SqsPublisher = Depends(get_sqs_publisher),
) -> OrderOut:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    normalized_key = idempotency_key.strip()
    if len(normalized_key) > 128:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key must not exceed 128 characters",
        )

    order, is_replay = await execute_checkout_saga(
        session=session,
        user_id=current_user.user_id,
        idempotency_key=normalized_key,
        items=payload.items,
        settings=get_settings(),
        service_client=service_client,
        sqs_publisher=sqs_publisher,
    )
    response.status_code = status.HTTP_200_OK if is_replay else status.HTTP_201_CREATED
    return order_to_out(order)


@router.get("", response_model=OrderListResponse)
async def list_orders(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> OrderListResponse:
    total = int(
        (
            await session.execute(
                select(func.count()).select_from(Order).where(Order.user_id == current_user.user_id)
            )
        ).scalar_one()
    )
    rows = (
        await session.execute(
            select(Order)
            .where(Order.user_id == current_user.user_id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()

    return OrderListResponse(
        items=[order_to_out(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{order_id}", response_model=OrderOut)
async def get_order(
    order_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> OrderOut:
    order = (
        await session.execute(
            select(Order).where(Order.id == order_id, Order.user_id == current_user.user_id)
        )
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order_to_out(order)
