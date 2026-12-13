import os
import uuid

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from app.db import Base
from app.models import Reservation, ReservationItem, ReservationStatus, StockItem


def test_inventory_metadata_schema() -> None:
    assert Base.metadata.schema == "inventory"
    table_names = set(Base.metadata.tables.keys())
    assert table_names == {
        "inventory.stock_items",
        "inventory.reservations",
        "inventory.reservation_items",
    }


def test_alembic_script_directory_loads() -> None:
    cfg = Config("alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["0001_initial_inventory"]


@pytest.mark.asyncio
async def test_models_constraints_on_sqlite() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"inventory": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        pid = uuid.uuid4()
        oid = uuid.uuid4()
        session.add(StockItem(product_id=pid, available=10, reserved=0))
        res = Reservation(order_id=oid, status=ReservationStatus.RESERVED)
        res.items.append(ReservationItem(product_id=pid, quantity=2))
        session.add(res)
        await session.commit()

        # Negative available must violate check constraint
        session.add(StockItem(product_id=uuid.uuid4(), available=-1, reserved=0))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    await engine.dispose()
