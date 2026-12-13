from uuid import UUID

import pytest
import redis.asyncio as aioredis
from httpx import AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError

from app.db import get_session_factory
from app.models import User, UserRole
from app.product_cache import LIST_VERSION_KEY, product_detail_key
from app.redis_client import get_redis, get_redis_client
from app.security import create_access_token, hash_password


async def _create_user_and_token(email: str, role: str) -> str:
    async with get_session_factory()() as session:
        async with session.begin():
            user = User(
                email=email,
                password_hash=await hash_password("TestPass123!"),
                full_name="Test User",
                role=role,
            )
            session.add(user)
            await session.flush()
            return create_access_token(user_id=user.id, email=user.email, role=user.role)


@pytest.mark.asyncio
async def test_non_admin_forbidden_on_product_mutations(client: AsyncClient) -> None:
    customer_token = await _create_user_and_token("customer@example.com", UserRole.CUSTOMER)
    admin_token = await _create_user_and_token("admin@example.com", UserRole.ADMIN)

    payload = {
        "sku": "TEST-100",
        "name": "Test Item",
        "description": "Desc",
        "price_cents": 1999,
        "category": "Accessories",
    }

    # Unauthenticated -> 401
    unauth = await client.post("/api/products", json=payload)
    assert unauth.status_code == 401

    # Customer -> 403 on create, update, delete
    cust_create = await client.post(
        "/api/products",
        json=payload,
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert cust_create.status_code == 403

    # Admin creates product
    created = await client.post(
        "/api/products",
        json=payload,
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    cust_update = await client.put(
        f"/api/products/{pid}",
        json={"price_cents": 2500},
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert cust_update.status_code == 403

    cust_delete = await client.delete(
        f"/api/products/{pid}",
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert cust_delete.status_code == 403


@pytest.mark.asyncio
async def test_product_caching_and_invalidation_after_update_and_delete(
    client: AsyncClient,
) -> None:
    admin_token = await _create_user_and_token("admin-cache@example.com", UserRole.ADMIN)
    headers = {"Authorization": f"Bearer {admin_token}"}

    created = await client.post(
        "/api/products",
        json={
            "sku": "CACHE-001",
            "name": "Initial Name",
            "description": "Initial Desc",
            "price_cents": 5000,
            "category": "Audio",
        },
        headers=headers,
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    redis = get_redis_client()

    # First read populates detail and list cache
    list1 = await client.get("/api/products", params={"category": "Audio"})
    assert list1.status_code == 200
    assert list1.json()["total"] == 1
    assert list1.json()["items"][0]["price_cents"] == 5000

    detail1 = await client.get(f"/api/products/{pid}")
    assert detail1.status_code == 200
    assert detail1.json()["name"] == "Initial Name"
    version_before = int(await redis.get(LIST_VERSION_KEY))
    assert await redis.get(product_detail_key(version_before, pid)) is not None

    # Admin update bumps catalog cache version (bypassing old detail & list keys)
    updated = await client.put(
        f"/api/products/{pid}",
        json={"name": "Updated Name", "price_cents": 6500},
        headers=headers,
    )
    assert updated.status_code == 200
    version_after = int(await redis.get(LIST_VERSION_KEY))
    assert version_after == version_before + 1
    assert await redis.get(product_detail_key(version_after, pid)) is None

    # Subsequent reads reflect updated values (not stale cache)
    detail2 = await client.get(f"/api/products/{pid}")
    assert detail2.status_code == 200
    assert detail2.json()["name"] == "Updated Name"
    assert detail2.json()["price_cents"] == 6500

    list2 = await client.get("/api/products", params={"category": "Audio"})
    assert list2.status_code == 200
    assert list2.json()["items"][0]["price_cents"] == 6500

    # Admin soft-delete bumps version and hides product
    deleted = await client.delete(f"/api/products/{pid}", headers=headers)
    assert deleted.status_code == 204
    version_after_del = int(await redis.get(LIST_VERSION_KEY))
    assert version_after_del == version_after + 1
    assert await redis.get(product_detail_key(version_after_del, pid)) is None

    detail_after_del = await client.get(f"/api/products/{pid}")
    assert detail_after_del.status_code == 404

    list_after_del = await client.get("/api/products", params={"category": "Audio"})
    assert list_after_del.status_code == 200
    assert list_after_del.json()["total"] == 0


@pytest.mark.asyncio
async def test_product_reads_fallback_to_postgres_when_redis_fails(
    client: AsyncClient,
) -> None:
    admin_token = await _create_user_and_token("admin-fallback@example.com", UserRole.ADMIN)
    created = await client.post(
        "/api/products",
        json={
            "sku": "FALLBACK-001",
            "name": "Resilient Keyboard",
            "description": "Works without Redis",
            "price_cents": 9900,
            "category": "Electronics",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert created.status_code == 201
    pid = UUID(created.json()["id"])

    class BrokenRedis:
        async def get(self, *_args, **_kwargs):
            raise RedisConnectionError("Simulated Redis outage")

        async def setex(self, *_args, **_kwargs):
            raise RedisConnectionError("Simulated Redis outage")

    async def broken_redis_dep():
        return BrokenRedis()

    # Override get_redis on the underlying ASGI app
    asgi_app = client._transport.app  # type: ignore[attr-defined]
    asgi_app.dependency_overrides[get_redis] = broken_redis_dep
    try:
        list_resp = await client.get("/api/products", params={"search": "Resilient"})
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1
        assert list_resp.json()["items"][0]["id"] == str(pid)

        detail_resp = await client.get(f"/api/products/{pid}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["name"] == "Resilient Keyboard"
    finally:
        asgi_app.dependency_overrides.pop(get_redis, None)


@pytest.mark.asyncio
async def test_list_products_update_between_db_query_and_cache_write(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_token = await _create_user_and_token("admin-race@example.com", UserRole.ADMIN)
    headers = {"Authorization": f"Bearer {admin_token}"}

    created = await client.post(
        "/api/products",
        json={
            "sku": "RACE-001",
            "name": "Race Keyboard",
            "description": "Original",
            "price_cents": 5000,
            "category": "Race",
        },
        headers=headers,
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    import app.product_routes as product_routes

    original_set = product_routes.set_cached_product_list
    injected = {"done": False}

    async def intercepting_set_cached_product_list(
        redis_client,
        version,
        limit,
        offset,
        category,
        search,
        payload,
    ):
        if not injected["done"]:
            injected["done"] = True
            upd = await client.put(
                f"/api/products/{pid}",
                json={"price_cents": 7777},
                headers=headers,
            )
            assert upd.status_code == 200
        return await original_set(
            redis_client,
            version,
            limit,
            offset,
            category,
            search,
            payload,
        )

    monkeypatch.setattr(
        product_routes,
        "set_cached_product_list",
        intercepting_set_cached_product_list,
    )

    first = await client.get("/api/products", params={"category": "Race"})
    assert first.status_code == 200
    assert injected["done"] is True

    # Next read MUST see updated 7777, not stale 5000 poisoned into the new cache version
    second = await client.get("/api/products", params={"category": "Race"})
    assert second.status_code == 200
    assert second.json()["items"][0]["price_cents"] == 7777


@pytest.mark.asyncio
async def test_get_product_update_between_db_query_and_cache_write(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_token = await _create_user_and_token("admin-detail-race@example.com", UserRole.ADMIN)
    headers = {"Authorization": f"Bearer {admin_token}"}

    created = await client.post(
        "/api/products",
        json={
            "sku": "RACE-DETAIL-001",
            "name": "Race Detail Keyboard",
            "description": "Original",
            "price_cents": 4000,
            "category": "RaceDetail",
        },
        headers=headers,
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    import app.product_routes as product_routes

    original_set = product_routes.set_cached_product
    injected = {"done": False}

    async def intercepting_set_cached_product(
        redis_client,
        version,
        product_id,
        payload,
    ):
        if not injected["done"]:
            injected["done"] = True
            upd = await client.put(
                f"/api/products/{pid}",
                json={"price_cents": 8888},
                headers=headers,
            )
            assert upd.status_code == 200
        return await original_set(redis_client, version, product_id, payload)

    monkeypatch.setattr(
        product_routes,
        "set_cached_product",
        intercepting_set_cached_product,
    )

    first = await client.get(f"/api/products/{pid}")
    assert first.status_code == 200
    assert injected["done"] is True

    # Next detail read MUST see 8888, not stale 4000 poisoned into the new cache version
    second = await client.get(f"/api/products/{pid}")
    assert second.status_code == 200
    assert second.json()["price_cents"] == 8888
