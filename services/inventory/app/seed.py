import asyncio
import logging
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db import dispose_engine, get_session_factory
from app.logging_config import configure_logging
from app.models import StockItem

logger = logging.getLogger(__name__)

SHOPSPHERE_PRODUCT_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

SEED_STOCK_BY_SKU: dict[str, int] = {
    "SHOP-001": 50,
    "SHOP-002": 35,
    "SHOP-003": 40,
    "SHOP-004": 25,
    "SHOP-005": 60,
    "SHOP-006": 15,
    "SHOP-007": 30,
    "SHOP-008": 20,
}


def product_id_for_sku(sku: str) -> UUID:
    """Derive the deterministic product UUIDv5 shared with the catalog service."""
    return uuid5(SHOPSPHERE_PRODUCT_NAMESPACE, sku)


async def seed_inventory(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Insert missing seed stock rows idempotently. Returns count of newly inserted rows."""
    inserted = 0
    async with session_factory() as session:
        async with session.begin():
            existing_rows = await session.execute(select(StockItem.product_id))
            existing_ids = set(existing_rows.scalars().all())
            for sku, available in SEED_STOCK_BY_SKU.items():
                pid = product_id_for_sku(sku)
                if pid not in existing_ids:
                    session.add(StockItem(product_id=pid, available=available, reserved=0))
                    inserted += 1
    return inserted


async def _main() -> None:
    settings = get_settings()
    configure_logging(service_name=settings.service_name, log_level=settings.log_level)
    try:
        inserted = await seed_inventory(get_session_factory())
        logger.info("Inventory seed completed", extra={"inserted": inserted})
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
