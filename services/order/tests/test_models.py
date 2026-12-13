import uuid

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError

from app.db import Base, get_session_factory
from app.models import Order, OrderItem, OrderStatus


def test_orders_metadata_schema() -> None:
    assert Base.metadata.schema == "orders"
    assert set(Base.metadata.tables.keys()) == {"orders.orders", "orders.order_items"}


def test_alembic_script_directory_loads() -> None:
    cfg = Config("alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0001_initial_orders"]


@pytest.mark.asyncio
async def test_postgres_order_idempotency_and_constraints(clean_state: None) -> None:
    factory = get_session_factory()
    async with factory() as session:
        uid = uuid.uuid4()
        order = Order(
            user_id=uid,
            idempotency_key="idem-1",
            request_hash="abc",
            status=OrderStatus.PENDING,
            total_amount_cents=1000,
        )
        order.items.append(
            OrderItem(
                product_id=uuid.uuid4(),
                product_name="Keyboard",
                unit_price_cents=1000,
                quantity=1,
                line_total_cents=1000,
            )
        )
        session.add(order)
        await session.commit()

        dup = Order(
            user_id=uid,
            idempotency_key="idem-1",
            request_hash="abc",
            status=OrderStatus.PENDING,
            total_amount_cents=1000,
        )
        session.add(dup)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()
