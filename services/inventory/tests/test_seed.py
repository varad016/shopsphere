import os
from uuid import UUID, uuid5

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from app.db import Base
from app.models import StockItem
from app.seed import (
    SEED_STOCK_BY_SKU,
    SHOPSPHERE_PRODUCT_NAMESPACE,
    product_id_for_sku,
    seed_inventory,
)


def test_shop_001_deterministic_uuid5() -> None:
    expected = UUID("8856913a-f78c-5491-b649-40c2f02b412d")
    assert SHOPSPHERE_PRODUCT_NAMESPACE == UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
    assert product_id_for_sku("SHOP-001") == expected
    assert product_id_for_sku("SHOP-001") == uuid5(SHOPSPHERE_PRODUCT_NAMESPACE, "SHOP-001")


@pytest.mark.asyncio
async def test_seed_inventory_idempotent() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"inventory": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    first = await seed_inventory(session_factory)
    second = await seed_inventory(session_factory)

    assert first == len(SEED_STOCK_BY_SKU)
    assert second == 0

    async with session_factory() as session:
        rows = (await session.execute(select(StockItem))).scalars().all()
        assert len(rows) == len(SEED_STOCK_BY_SKU)
        by_id = {row.product_id: row for row in rows}
        assert by_id[product_id_for_sku("SHOP-001")].available == SEED_STOCK_BY_SKU["SHOP-001"]

    await engine.dispose()
