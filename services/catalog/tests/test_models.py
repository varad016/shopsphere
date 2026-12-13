import uuid

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError

from app.db import Base, get_session_factory
from app.models import Product, User, UserRole


def test_catalog_metadata_schema() -> None:
    assert Base.metadata.schema == "catalog"
    assert set(Base.metadata.tables.keys()) == {"catalog.users", "catalog.products"}


def test_alembic_script_directory_loads() -> None:
    cfg = Config("alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0001_initial_catalog"]


@pytest.mark.asyncio
async def test_postgres_user_and_product_constraints(clean_state: None) -> None:
    session_factory = get_session_factory()
    async with session_factory() as session:
        user = User(
            email="model@example.com",
            password_hash="hashed",
            full_name="Model Test",
            role=UserRole.CUSTOMER,
        )
        session.add(user)
        await session.commit()

        dup = User(
            email="model@example.com",
            password_hash="hashed2",
            full_name="Dup",
        )
        session.add(dup)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        bad_product = Product(
            id=uuid.uuid4(),
            sku="BAD-NEG",
            name="Invalid",
            price_cents=-10,
        )
        session.add(bad_product)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()
