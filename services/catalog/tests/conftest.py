import asyncio
import os
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

TEST_DB = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test",
)
TEST_REDIS = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6379/1")
TEST_JWT_SECRET = "test-jwt-secret-key-for-catalog-tests"

os.environ["DATABASE_URL"] = TEST_DB
os.environ["REDIS_URL"] = TEST_REDIS
os.environ["JWT_SECRET"] = TEST_JWT_SECRET
os.environ["DB_SCHEMA"] = "catalog"


@pytest.fixture(scope="session", autouse=True)
def apply_catalog_migrations() -> None:
    """Run Alembic migrations once against the dedicated PostgreSQL test database."""
    from app.config import get_settings

    get_settings.cache_clear()
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")


@pytest.fixture
async def clean_state() -> AsyncIterator[None]:
    """Reset PostgreSQL catalog tables and Redis test DB before each test."""
    from app.config import get_settings
    from app.db import dispose_engine, get_engine
    from app.redis_client import close_redis, get_redis_client

    get_settings.cache_clear()
    await dispose_engine()
    await close_redis()

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE TABLE catalog.products, catalog.users CASCADE"))

    redis_client = get_redis_client()
    await redis_client.flushdb()

    yield

    await close_redis()
    await dispose_engine()
    get_settings.cache_clear()


@pytest.fixture
async def client(clean_state: None) -> AsyncIterator[AsyncClient]:
    """Yield an AsyncClient wired to a fresh FastAPI app against real Postgres + Redis."""
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac
