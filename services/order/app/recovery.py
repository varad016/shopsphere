import logging
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients import ServiceHttpClient
from app.config import Settings
from app.models import (
    EventStatus,
    Order,
    OrderStatus,
    PaymentStatus,
    StockStatus,
    utc_now,
)
from app.sqs import SqsPublisher

logger = logging.getLogger(__name__)


async def _claim_next_order(
    session: AsyncSession,
    where_clauses: list,
    exclude_ids: set[UUID],
) -> Order | None:
    """Claim one eligible order row using FOR UPDATE SKIP LOCKED for multi-replica safety."""
    clauses = list(where_clauses)
    if exclude_ids:
        clauses.append(Order.id.not_in(exclude_ids))
    stmt = (
        select(Order)
        .where(*clauses)
        .order_by(Order.updated_at.asc(), Order.id.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def recover_stuck_pending_orders(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> int:
    """Transition orders stuck in PENDING beyond ORDER_STUCK_TIMEOUT_SECONDS to FAILED."""
    cutoff = utc_now() - timedelta(seconds=settings.order_stuck_timeout_seconds)
    recovered = 0
    seen_ids: set[UUID] = set()

    for _ in range(settings.recovery_batch_size):
        async with session_factory() as session:
            async with session.begin():
                order = await _claim_next_order(
                    session,
                    [Order.status == OrderStatus.PENDING, Order.updated_at < cutoff],
                    seen_ids,
                )
                if order is None:
                    break
                seen_ids.add(order.id)

                now = utc_now()
                res = await session.execute(
                    update(Order)
                    .where(Order.id == order.id, Order.status == OrderStatus.PENDING)
                    .values(
                        status=OrderStatus.FAILED,
                        payment_status=PaymentStatus.FAILED,
                        stock_status=StockStatus.RELEASE_PENDING,
                        event_status=EventStatus.PENDING,
                        failure_reason="saga_timeout_recovered",
                        updated_at=now,
                    )
                    .returning(Order.id)
                )
                if res.scalar_one_or_none() is not None:
                    recovered += 1
                    logger.warning(
                        "Recovered stuck PENDING order",
                        extra={"order_id": str(order.id)},
                    )
    return recovered


async def recover_pending_commits(
    session_factory: async_sessionmaker[AsyncSession],
    service_client: ServiceHttpClient,
    settings: Settings,
) -> int:
    """Retry inventory commit for CONFIRMED orders stuck in COMMIT_PENDING."""
    committed = 0
    seen_ids: set[UUID] = set()

    for _ in range(settings.recovery_batch_size):
        async with session_factory() as session:
            async with session.begin():
                order = await _claim_next_order(
                    session,
                    [Order.stock_status == StockStatus.COMMIT_PENDING],
                    seen_ids,
                )
                if order is None:
                    break
                seen_ids.add(order.id)

                if await service_client.commit_stock(order.id):
                    res = await session.execute(
                        update(Order)
                        .where(
                            Order.id == order.id,
                            Order.stock_status == StockStatus.COMMIT_PENDING,
                        )
                        .values(stock_status=StockStatus.COMMITTED, updated_at=utc_now())
                        .returning(Order.id)
                    )
                    if res.scalar_one_or_none() is not None:
                        committed += 1
                        logger.info(
                            "Recovered pending inventory commit",
                            extra={"order_id": str(order.id)},
                        )
    return committed


async def recover_pending_releases(
    session_factory: async_sessionmaker[AsyncSession],
    service_client: ServiceHttpClient,
    settings: Settings,
) -> int:
    """Retry inventory release for FAILED orders stuck in RELEASE_PENDING."""
    released = 0
    seen_ids: set[UUID] = set()

    for _ in range(settings.recovery_batch_size):
        async with session_factory() as session:
            async with session.begin():
                order = await _claim_next_order(
                    session,
                    [Order.stock_status == StockStatus.RELEASE_PENDING],
                    seen_ids,
                )
                if order is None:
                    break
                seen_ids.add(order.id)

                if await service_client.release_stock(order.id):
                    res = await session.execute(
                        update(Order)
                        .where(
                            Order.id == order.id,
                            Order.stock_status == StockStatus.RELEASE_PENDING,
                        )
                        .values(stock_status=StockStatus.RELEASED, updated_at=utc_now())
                        .returning(Order.id)
                    )
                    if res.scalar_one_or_none() is not None:
                        released += 1
                        logger.info(
                            "Recovered pending inventory release",
                            extra={"order_id": str(order.id)},
                        )
    return released


async def recover_pending_events(
    session_factory: async_sessionmaker[AsyncSession],
    sqs_publisher: SqsPublisher,
    settings: Settings,
) -> int:
    """Republish CONFIRMED or FAILED orders whose SQS publish is still PENDING."""
    published = 0
    seen_ids: set[UUID] = set()

    for _ in range(settings.recovery_batch_size):
        async with session_factory() as session:
            async with session.begin():
                order = await _claim_next_order(
                    session,
                    [
                        Order.status.in_([OrderStatus.CONFIRMED, OrderStatus.FAILED]),
                        Order.event_status == EventStatus.PENDING,
                    ],
                    seen_ids,
                )
                if order is None:
                    break
                seen_ids.add(order.id)

                if await sqs_publisher.publish_order_event(order, request_id="recovery"):
                    now = utc_now()
                    res = await session.execute(
                        update(Order)
                        .where(Order.id == order.id, Order.event_status == EventStatus.PENDING)
                        .values(
                            event_status=EventStatus.PUBLISHED,
                            published_at=now,
                            updated_at=now,
                        )
                        .returning(Order.id)
                    )
                    if res.scalar_one_or_none() is not None:
                        published += 1
                        logger.info(
                            "Recovered pending SQS event publish",
                            extra={"order_id": str(order.id), "event_id": str(order.event_id)},
                        )
    return published


async def recover_once(
    session_factory: async_sessionmaker[AsyncSession],
    service_client: ServiceHttpClient,
    sqs_publisher: SqsPublisher,
    settings: Settings,
) -> dict[str, int]:
    """Execute one full multi-replica-safe recovery sweep across all 4 queues."""
    stuck = await recover_stuck_pending_orders(session_factory, settings)
    commits = await recover_pending_commits(session_factory, service_client, settings)
    releases = await recover_pending_releases(session_factory, service_client, settings)
    events = await recover_pending_events(session_factory, sqs_publisher, settings)
    return {
        "stuck_recovered": stuck,
        "commits_succeeded": commits,
        "releases_succeeded": releases,
        "events_published": events,
    }
