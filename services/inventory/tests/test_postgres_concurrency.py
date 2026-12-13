import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; skipping real PostgreSQL concurrency tests",
)


@pytest.fixture
async def pg_client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    assert TEST_DATABASE_URL is not None
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DB_SCHEMA", "inventory")

    from app.config import get_settings
    from app.db import dispose_engine, get_engine
    from app.main import create_app

    get_settings.cache_clear()
    await dispose_engine()

    # Run Alembic migrations cleanly against real PostgreSQL in a separate thread
    alembic_cfg = Config("alembic.ini")
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    # Clean tables before each test run
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE inventory.reservation_items, inventory.reservations, inventory.stock_items CASCADE"
            )
        )

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client

    await dispose_engine()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_postgres_concurrent_reserve_last_item_never_oversells(pg_client: AsyncClient) -> None:
    product_id = str(uuid.uuid4())
    seed_resp = await pg_client.put(
        f"/internal/inventory/stock/{product_id}",
        json={"available": 1},
    )
    assert seed_resp.status_code == 200

    async def attempt_reserve(order_id: str):
        return await pg_client.post(
            "/internal/inventory/reserve",
            json={
                "order_id": order_id,
                "items": [{"product_id": product_id, "quantity": 1}],
            },
        )

    order_ids = [str(uuid.uuid4()) for _ in range(10)]
    responses = await asyncio.gather(*(attempt_reserve(oid) for oid in order_ids))

    statuses = [r.status_code for r in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 9

    stock = (await pg_client.get(f"/internal/inventory/stock/{product_id}")).json()
    assert stock["available"] == 0
    assert stock["reserved"] == 1


@pytest.mark.asyncio
async def test_postgres_concurrent_same_order_id_idempotent(pg_client: AsyncClient) -> None:
    product_id = str(uuid.uuid4())
    await pg_client.put(f"/internal/inventory/stock/{product_id}", json={"available": 5})

    shared_order_id = str(uuid.uuid4())

    async def attempt_reserve():
        return await pg_client.post(
            "/internal/inventory/reserve",
            json={
                "order_id": shared_order_id,
                "items": [{"product_id": product_id, "quantity": 2}],
            },
        )

    responses = await asyncio.gather(*(attempt_reserve() for _ in range(6)))
    assert all(r.status_code == 200 for r in responses)

    stock = (await pg_client.get(f"/internal/inventory/stock/{product_id}")).json()
    assert stock["available"] == 3
    assert stock["reserved"] == 2


@pytest.mark.asyncio
async def test_postgres_concurrent_identical_reserves_available_one_repeated(
    pg_client: AsyncClient,
) -> None:
    for _ in range(20):
        product_id = str(uuid.uuid4())
        seed_resp = await pg_client.put(
            f"/internal/inventory/stock/{product_id}",
            json={"available": 1},
        )
        assert seed_resp.status_code == 200

        order_id = str(uuid.uuid4())

        async def attempt_reserve():
            return await pg_client.post(
                "/internal/inventory/reserve",
                json={
                    "order_id": order_id,
                    "items": [{"product_id": product_id, "quantity": 1}],
                },
            )

        r1, r2 = await asyncio.gather(attempt_reserve(), attempt_reserve())
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json()["status"] == "RESERVED"
        assert r2.json()["status"] == "RESERVED"

        stock = (await pg_client.get(f"/internal/inventory/stock/{product_id}")).json()
        assert stock["available"] == 0
        assert stock["reserved"] == 1


@pytest.mark.asyncio
async def test_postgres_concurrent_reserve_and_release_same_order(pg_client: AsyncClient) -> None:
    product_id = str(uuid.uuid4())
    await pg_client.put(f"/internal/inventory/stock/{product_id}", json={"available": 5})

    order_id = str(uuid.uuid4())

    reserve_task = pg_client.post(
        "/internal/inventory/reserve",
        json={
            "order_id": order_id,
            "items": [{"product_id": product_id, "quantity": 2}],
        },
    )
    release_task = pg_client.post(
        "/internal/inventory/release",
        json={"order_id": order_id},
    )
    res_resp, rel_resp = await asyncio.gather(reserve_task, release_task)

    assert rel_resp.status_code == 200
    assert res_resp.status_code in (200, 409)

    # Follow-up release must leave full stock available and 0 reserved
    final_rel = await pg_client.post("/internal/inventory/release", json={"order_id": order_id})
    assert final_rel.status_code == 200
    assert final_rel.json()["status"] == "RELEASED"

    stock = (await pg_client.get(f"/internal/inventory/stock/{product_id}")).json()
    assert stock["available"] == 5
    assert stock["reserved"] == 0
