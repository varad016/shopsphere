import logging
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Reservation, ReservationItem, ReservationStatus, StockItem, utc_now
from app.schemas import (
    OrderActionResponse,
    ReserveItemIn,
    ReserveItemOut,
    ReserveResponse,
    StockResponse,
)

logger = logging.getLogger(__name__)


class InsufficientStockError(Exception):
    """Raised when available stock cannot satisfy a reservation request."""

    def __init__(self, product_id: UUID, requested: int, available: int) -> None:
        self.product_id = product_id
        self.requested = requested
        self.available = available
        super().__init__("Insufficient stock")


def _to_stock_response(stock: StockItem) -> StockResponse:
    return StockResponse(
        product_id=stock.product_id,
        available=stock.available,
        reserved=stock.reserved,
        updated_at=stock.updated_at,
    )


def _normalized_item_map(items: list[ReserveItemIn] | list[ReservationItem]) -> dict[UUID, int]:
    return {item.product_id: item.quantity for item in items}


def _handle_existing_reservation(
    reservation: Reservation,
    requested_items: list[ReserveItemIn],
) -> ReserveResponse:
    existing_map = _normalized_item_map(reservation.items)
    requested_map = _normalized_item_map(requested_items)

    if reservation.status == ReservationStatus.RELEASED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reservation for order_id was already released",
        )

    if reservation.status in (ReservationStatus.RESERVED, ReservationStatus.COMMITTED):
        if existing_map == requested_map:
            return ReserveResponse(
                order_id=reservation.order_id,
                status=reservation.status,
                items=[
                    ReserveItemOut(product_id=pid, quantity=existing_map[pid])
                    for pid in sorted(existing_map.keys(), key=str)
                ],
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reservation already exists with different items",
        )

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Unsupported reservation state: {reservation.status}",
    )


async def get_stock(session: AsyncSession, product_id: UUID) -> StockResponse:
    """Return current stock for a product or 404."""
    result = await session.execute(select(StockItem).where(StockItem.product_id == product_id))
    stock = result.scalar_one_or_none()
    if stock is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product stock not found")
    return _to_stock_response(stock)


async def upsert_stock(session: AsyncSession, product_id: UUID, available: int) -> StockResponse:
    """Create or update available stock for a product."""
    try:
        async with session.begin():
            result = await session.execute(
                select(StockItem)
                .where(StockItem.product_id == product_id)
                .with_for_update()
            )
            stock = result.scalar_one_or_none()
            if stock is None:
                stock = StockItem(product_id=product_id, available=available, reserved=0)
                session.add(stock)
            else:
                stock.available = available
                stock.updated_at = utc_now()
            await session.flush()
            return _to_stock_response(stock)
    except IntegrityError:
        await session.rollback()
        async with session.begin():
            result = await session.execute(
                select(StockItem)
                .where(StockItem.product_id == product_id)
                .with_for_update()
            )
            stock = result.scalar_one()
            stock.available = available
            stock.updated_at = utc_now()
            await session.flush()
            return _to_stock_response(stock)


async def reserve_stock(
    session: AsyncSession,
    order_id: UUID,
    items: list[ReserveItemIn],
) -> ReserveResponse:
    """Atomically reserve stock for an order, idempotent by order_id."""
    try:
        async with session.begin():
            existing_res = (
                await session.execute(
                    select(Reservation)
                    .where(Reservation.order_id == order_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if existing_res is not None:
                return _handle_existing_reservation(existing_res, items)

            requested_pids = [item.product_id for item in items]
            stock_rows = (
                await session.execute(
                    select(StockItem)
                    .where(StockItem.product_id.in_(requested_pids))
                    .order_by(StockItem.product_id)
                    .with_for_update()
                )
            ).scalars().all()
            stock_by_pid = {row.product_id: row for row in stock_rows}

            # Re-check reservation after acquiring stock_items locks: a concurrent
            # request for the same order_id may have committed while we waited.
            existing_res = (
                await session.execute(
                    select(Reservation)
                    .where(Reservation.order_id == order_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if existing_res is not None:
                return _handle_existing_reservation(existing_res, items)

            for item in items:
                stock = stock_by_pid.get(item.product_id)
                if stock is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Stock record not found for product {item.product_id}",
                    )
                if stock.available < item.quantity:
                    raise InsufficientStockError(
                        product_id=item.product_id,
                        requested=item.quantity,
                        available=stock.available,
                    )

            now = utc_now()
            for item in items:
                stock = stock_by_pid[item.product_id]
                stock.available -= item.quantity
                stock.reserved += item.quantity
                stock.updated_at = now

            reservation = Reservation(
                order_id=order_id,
                status=ReservationStatus.RESERVED,
                created_at=now,
                updated_at=now,
            )
            for item in items:
                reservation.items.append(
                    ReservationItem(product_id=item.product_id, quantity=item.quantity)
                )
            session.add(reservation)
            await session.flush()

            logger.info(
                "Stock reserved",
                extra={"order_id": str(order_id), "item_count": len(items)},
            )
            return ReserveResponse(
                order_id=order_id,
                status=ReservationStatus.RESERVED,
                items=[ReserveItemOut(product_id=i.product_id, quantity=i.quantity) for i in items],
            )
    except IntegrityError:
        await session.rollback()
        logger.info("Concurrent reserve conflict resolved via re-read", extra={"order_id": str(order_id)})
        async with session.begin():
            existing_res = (
                await session.execute(
                    select(Reservation)
                    .where(Reservation.order_id == order_id)
                    .with_for_update()
                )
            ).scalar_one()
            return _handle_existing_reservation(existing_res, items)


async def commit_reservation(session: AsyncSession, order_id: UUID) -> OrderActionResponse:
    """Finalize a RESERVED reservation to COMMITTED, idempotent by order_id."""
    async with session.begin():
        reservation = (
            await session.execute(
                select(Reservation)
                .where(Reservation.order_id == order_id)
                .with_for_update()
            )
        ).scalar_one_or_none()

        if reservation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Reservation not found",
            )

        if reservation.status == ReservationStatus.COMMITTED:
            return OrderActionResponse(order_id=order_id, status=ReservationStatus.COMMITTED)

        if reservation.status == ReservationStatus.RELEASED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot commit a released reservation",
            )

        pids = sorted((item.product_id for item in reservation.items), key=str)
        if pids:
            stock_rows = (
                await session.execute(
                    select(StockItem)
                    .where(StockItem.product_id.in_(pids))
                    .order_by(StockItem.product_id)
                    .with_for_update()
                )
            ).scalars().all()
            stock_by_pid = {row.product_id: row for row in stock_rows}
            now = utc_now()
            for item in reservation.items:
                stock = stock_by_pid[item.product_id]
                stock.reserved -= item.quantity
                stock.updated_at = now
        else:
            now = utc_now()

        reservation.status = ReservationStatus.COMMITTED
        reservation.committed_at = now
        reservation.updated_at = now
        await session.flush()

        logger.info("Reservation committed", extra={"order_id": str(order_id)})
        return OrderActionResponse(order_id=order_id, status=ReservationStatus.COMMITTED)


async def _release_existing_reservation(
    session: AsyncSession,
    reservation: Reservation,
) -> OrderActionResponse:
    if reservation.status == ReservationStatus.RELEASED:
        return OrderActionResponse(
            order_id=reservation.order_id,
            status=ReservationStatus.RELEASED,
        )

    if reservation.status == ReservationStatus.COMMITTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot release an already committed reservation",
        )

    pids = sorted((item.product_id for item in reservation.items), key=str)
    now = utc_now()
    if pids:
        stock_rows = (
            await session.execute(
                select(StockItem)
                .where(StockItem.product_id.in_(pids))
                .order_by(StockItem.product_id)
                .with_for_update()
            )
        ).scalars().all()
        stock_by_pid = {row.product_id: row for row in stock_rows}
        for item in reservation.items:
            stock = stock_by_pid[item.product_id]
            stock.available += item.quantity
            stock.reserved -= item.quantity
            stock.updated_at = now

    reservation.status = ReservationStatus.RELEASED
    reservation.released_at = now
    reservation.updated_at = now
    await session.flush()

    logger.info("Reservation released", extra={"order_id": str(reservation.order_id)})
    return OrderActionResponse(
        order_id=reservation.order_id,
        status=ReservationStatus.RELEASED,
    )


async def release_reservation(session: AsyncSession, order_id: UUID) -> OrderActionResponse:
    """Release reserved stock or create a RELEASED tombstone, idempotent by order_id."""
    try:
        async with session.begin():
            reservation = (
                await session.execute(
                    select(Reservation)
                    .where(Reservation.order_id == order_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()

            if reservation is not None:
                return await _release_existing_reservation(session, reservation)

            now = utc_now()
            tombstone = Reservation(
                order_id=order_id,
                status=ReservationStatus.RELEASED,
                created_at=now,
                updated_at=now,
                released_at=now,
            )
            session.add(tombstone)
            await session.flush()

            logger.info("Release tombstone recorded", extra={"order_id": str(order_id)})
            return OrderActionResponse(order_id=order_id, status=ReservationStatus.RELEASED)
    except IntegrityError:
        await session.rollback()
        logger.info("Concurrent release conflict resolved via re-read", extra={"order_id": str(order_id)})
        async with session.begin():
            reservation = (
                await session.execute(
                    select(Reservation)
                    .where(Reservation.order_id == order_id)
                    .with_for_update()
                )
            ).scalar_one()
            return await _release_existing_reservation(session, reservation)
