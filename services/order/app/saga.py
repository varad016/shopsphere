import asyncio
import hashlib
import json
import logging
import random
import time
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import (
    ProductUnavailableError,
    ServiceHttpClient,
    UpstreamUnavailableError,
)
from app.config import Settings
from app.metrics import (
    ORDER_CHECKOUT_DURATION_SECONDS,
    ORDER_CREATED_TOTAL,
    ORDER_PAYMENT_FAILURES_TOTAL,
)
from app.models import (
    EventStatus,
    Order,
    OrderItem,
    OrderStatus,
    PaymentStatus,
    StockStatus,
    utc_now,
)
from app.schemas import OrderItemIn, OrderItemOut, OrderOut
from app.sqs import SqsPublisher

logger = logging.getLogger(__name__)


def compute_request_hash(items: list[OrderItemIn]) -> str:
    """Compute a deterministic SHA-256 hash over normalized order items."""
    canonical = json.dumps(
        [{"product_id": str(i.product_id), "quantity": i.quantity} for i in items],
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def order_to_out(order: Order) -> OrderOut:
    """Serialize ORM Order to OrderOut response schema."""
    return OrderOut(
        id=order.id,
        user_id=order.user_id,
        idempotency_key=order.idempotency_key,
        status=order.status,
        payment_status=order.payment_status,
        stock_status=order.stock_status,
        event_status=order.event_status,
        total_amount_cents=order.total_amount_cents,
        currency=order.currency,
        failure_reason=order.failure_reason,
        items=[
            OrderItemOut(
                product_id=item.product_id,
                product_name=item.product_name,
                unit_price_cents=item.unit_price_cents,
                quantity=item.quantity,
                line_total_cents=item.line_total_cents,
            )
            for item in order.items
        ],
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


async def simulate_payment(settings: Settings) -> bool:
    """Simulate payment processing honoring PAYMENT_FAILURE_RATE and optional latency."""
    if settings.payment_timeout_seconds > 0:
        await asyncio.sleep(settings.payment_timeout_seconds)
    if settings.payment_failure_rate <= 0.0:
        return True
    if settings.payment_failure_rate >= 1.0:
        return False
    return random.random() >= settings.payment_failure_rate


async def _reload_order(session: AsyncSession, order_id: UUID) -> Order:
    return (
        await session.execute(
            select(Order)
            .where(Order.id == order_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _transition_from_pending(
    session: AsyncSession,
    order_id: UUID,
    *,
    new_status: OrderStatus,
    payment_status: PaymentStatus,
    stock_status: StockStatus,
    event_status: EventStatus,
    failure_reason: str | None,
) -> bool:
    """Conditionally transition an order out of PENDING. Returns True if won."""
    result = await session.execute(
        update(Order)
        .where(Order.id == order_id, Order.status == OrderStatus.PENDING)
        .values(
            status=new_status,
            payment_status=payment_status,
            stock_status=stock_status,
            event_status=event_status,
            failure_reason=failure_reason,
            updated_at=utc_now(),
        )
        .returning(Order.id)
    )
    won = result.scalar_one_or_none() is not None
    await session.commit()
    return won


async def _transition_stock_status(
    session: AsyncSession,
    order_id: UUID,
    expected: StockStatus,
    target: StockStatus,
) -> bool:
    result = await session.execute(
        update(Order)
        .where(Order.id == order_id, Order.stock_status == expected)
        .values(stock_status=target, updated_at=utc_now())
        .returning(Order.id)
    )
    won = result.scalar_one_or_none() is not None
    await session.commit()
    return won


async def _mark_event_published(session: AsyncSession, order_id: UUID) -> bool:
    now = utc_now()
    result = await session.execute(
        update(Order)
        .where(Order.id == order_id, Order.event_status == EventStatus.PENDING)
        .values(event_status=EventStatus.PUBLISHED, published_at=now, updated_at=now)
        .returning(Order.id)
    )
    won = result.scalar_one_or_none() is not None
    await session.commit()
    return won


def _resolve_idempotency_conflict(existing: Order, request_hash: str) -> tuple[Order, bool]:
    if existing.request_hash != request_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key already used with a different payload",
        )
    return existing, True


async def execute_checkout_saga(
    *,
    session: AsyncSession,
    user_id: UUID,
    idempotency_key: str,
    items: list[OrderItemIn],
    settings: Settings,
    service_client: ServiceHttpClient,
    sqs_publisher: SqsPublisher,
) -> tuple[Order, bool]:
    """Run the checkout saga. Returns (order, is_idempotent_replay)."""
    started_at = time.perf_counter()
    request_hash = compute_request_hash(items)

    existing = (
        await session.execute(
            select(Order).where(
                Order.user_id == user_id,
                Order.idempotency_key == idempotency_key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _resolve_idempotency_conflict(existing, request_hash)

    try:
        products = await service_client.fetch_products_concurrently(
            [item.product_id for item in items]
        )
    except ProductUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.detail,
        ) from exc
    except UpstreamUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.detail,
        ) from exc

    currencies = {p.currency for p in products.values()}
    if len(currencies) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="All items in an order must share the same currency",
        )
    currency = next(iter(currencies))

    order_items: list[OrderItem] = []
    total_amount_cents = 0
    for item in items:
        product = products[item.product_id]
        line_total = product.price_cents * item.quantity
        total_amount_cents += line_total
        order_items.append(
            OrderItem(
                product_id=product.id,
                product_name=product.name,
                unit_price_cents=product.price_cents,
                quantity=item.quantity,
                line_total_cents=line_total,
            )
        )

    order = Order(
        user_id=user_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        status=OrderStatus.PENDING,
        payment_status=PaymentStatus.PENDING,
        stock_status=StockStatus.NONE,
        event_status=EventStatus.NONE,
        total_amount_cents=total_amount_cents,
        currency=currency,
    )
    order.items.extend(order_items)

    try:
        session.add(order)
        await session.commit()
        await session.refresh(order)
    except IntegrityError:
        await session.rollback()
        logger.info(
            "Concurrent Idempotency-Key conflict resolved via re-read",
            extra={"user_id": str(user_id), "idempotency_key": idempotency_key},
        )
        winner = (
            await session.execute(
                select(Order).where(
                    Order.user_id == user_id,
                    Order.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one()
        return _resolve_idempotency_conflict(winner, request_hash)

    # Step 1: Reserve inventory
    reserve_result = await service_client.reserve_stock(order.id, items)
    if not reserve_result.reserved:
        target_stock_status = (
            StockStatus.RELEASE_PENDING if reserve_result.uncertain else StockStatus.NONE
        )
        won = await _transition_from_pending(
            session,
            order.id,
            new_status=OrderStatus.FAILED,
            payment_status=PaymentStatus.PENDING,
            stock_status=target_stock_status,
            event_status=EventStatus.PENDING,
            failure_reason=reserve_result.failure_reason or "insufficient_stock",
        )
        final_order = await _reload_order(session, order.id)
        if not won:
            logger.warning(
                "Lost race transitioning order out of PENDING after reserve failure",
                extra={"order_id": str(order.id), "winning_status": final_order.status},
            )
            return final_order, False

        if reserve_result.uncertain and await service_client.release_stock(order.id):
            await _transition_stock_status(
                session,
                order.id,
                StockStatus.RELEASE_PENDING,
                StockStatus.RELEASED,
            )
            final_order = await _reload_order(session, order.id)

        if await sqs_publisher.publish_order_event(final_order):
            await _mark_event_published(session, order.id)
            final_order = await _reload_order(session, order.id)

        ORDER_CREATED_TOTAL.labels(status=OrderStatus.FAILED).inc()
        ORDER_CHECKOUT_DURATION_SECONDS.labels(outcome=OrderStatus.FAILED).observe(
            time.perf_counter() - started_at
        )
        return final_order, False

    # Step 2: Simulate payment
    payment_ok = await simulate_payment(settings)

    if payment_ok:
        won = await _transition_from_pending(
            session,
            order.id,
            new_status=OrderStatus.CONFIRMED,
            payment_status=PaymentStatus.SUCCEEDED,
            stock_status=StockStatus.COMMIT_PENDING,
            event_status=EventStatus.PENDING,
            failure_reason=None,
        )
        final_order = await _reload_order(session, order.id)
        if not won:
            logger.warning(
                "Lost race transitioning order to CONFIRMED; aborting commit and event publish",
                extra={"order_id": str(order.id), "winning_status": final_order.status},
            )
            return final_order, False

        if await service_client.commit_stock(order.id):
            await _transition_stock_status(
                session,
                order.id,
                StockStatus.COMMIT_PENDING,
                StockStatus.COMMITTED,
            )
            final_order = await _reload_order(session, order.id)

        if await sqs_publisher.publish_order_event(final_order):
            await _mark_event_published(session, order.id)
            final_order = await _reload_order(session, order.id)

        ORDER_CREATED_TOTAL.labels(status=OrderStatus.CONFIRMED).inc()
        ORDER_CHECKOUT_DURATION_SECONDS.labels(outcome=OrderStatus.CONFIRMED).observe(
            time.perf_counter() - started_at
        )
        return final_order, False

    # Payment failed -> mark FAILED and release reserved stock
    ORDER_PAYMENT_FAILURES_TOTAL.inc()
    won = await _transition_from_pending(
        session,
        order.id,
        new_status=OrderStatus.FAILED,
        payment_status=PaymentStatus.FAILED,
        stock_status=StockStatus.RELEASE_PENDING,
        event_status=EventStatus.PENDING,
        failure_reason="payment_failed",
    )
    final_order = await _reload_order(session, order.id)
    if not won:
        logger.warning(
            "Lost race transitioning order to FAILED after payment failure",
            extra={"order_id": str(order.id), "winning_status": final_order.status},
        )
        return final_order, False

    if await service_client.release_stock(order.id):
        await _transition_stock_status(
            session,
            order.id,
            StockStatus.RELEASE_PENDING,
            StockStatus.RELEASED,
        )
        final_order = await _reload_order(session, order.id)

    if await sqs_publisher.publish_order_event(final_order):
        await _mark_event_published(session, order.id)
        final_order = await _reload_order(session, order.id)

    ORDER_CREATED_TOTAL.labels(status=OrderStatus.FAILED).inc()
    ORDER_CHECKOUT_DURATION_SECONDS.labels(outcome=OrderStatus.FAILED).observe(
        time.perf_counter() - started_at
    )
    return final_order, False
