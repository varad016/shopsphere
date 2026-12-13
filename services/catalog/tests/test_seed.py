from uuid import UUID, uuid5

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import get_session_factory
from app.models import Product, User, UserRole
from app.seed import (
    SEED_PRODUCTS,
    SHOPSPHERE_PRODUCT_NAMESPACE,
    product_id_for_sku,
    seed_catalog,
)


def test_shop_001_deterministic_uuid5_matches_inventory() -> None:
    expected = UUID("8856913a-f78c-5491-b649-40c2f02b412d")
    assert SHOPSPHERE_PRODUCT_NAMESPACE == UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
    assert product_id_for_sku("SHOP-001") == expected
    assert product_id_for_sku("SHOP-001") == uuid5(SHOPSPHERE_PRODUCT_NAMESPACE, "SHOP-001")


@pytest.mark.asyncio
async def test_seed_catalog_idempotent_and_optional_admin(
    clean_state: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SEED_ADMIN_EMAIL", "Admin@ShopSphere.Test")
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "AdminPass123!")
    get_settings.cache_clear()

    factory = get_session_factory()
    first = await seed_catalog(factory)
    second = await seed_catalog(factory)

    assert first == {"products_inserted": len(SEED_PRODUCTS), "users_inserted": 1}
    assert second == {"products_inserted": 0, "users_inserted": 0}

    async with factory() as session:
        products = (await session.execute(select(Product))).scalars().all()
        assert len(products) == len(SEED_PRODUCTS)
        by_sku = {p.sku: p for p in products}
        assert by_sku["SHOP-001"].id == UUID("8856913a-f78c-5491-b649-40c2f02b412d")

        admin = (
            await session.execute(select(User).where(User.email == "admin@shopsphere.test"))
        ).scalar_one()
        assert admin.role == UserRole.ADMIN
