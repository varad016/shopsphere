import asyncio
import uuid

import pytest
from httpx import AsyncClient

from app.db import get_session_factory
from app.models import Product
from app.redis_client import get_redis_client
from app.seed import product_id_for_sku, seed_catalog


async def _register_customer(client: AsyncClient, email: str) -> tuple[str, str]:
    resp = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "CustomerPass123!",
            "full_name": "Cart Customer",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    return data["user"]["id"], data["access_token"]


@pytest.mark.asyncio
async def test_cart_crud_and_ttl_in_redis(client: AsyncClient) -> None:
    await seed_catalog(get_session_factory())
    user_id, token = await _register_customer(client, "cart-crud@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    p1 = str(product_id_for_sku("SHOP-001"))  # 12900 cents
    p2 = str(product_id_for_sku("SHOP-002"))  # 6900 cents

    empty = await client.get("/api/cart", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total_cents"] == 0

    add1 = await client.post("/api/cart/items", json={"product_id": p1, "quantity": 2}, headers=headers)
    assert add1.status_code == 200
    assert add1.json()["total_cents"] == 25800
    assert add1.json()["ttl_seconds"] > 0

    add2 = await client.post("/api/cart/items", json={"product_id": p2, "quantity": 1}, headers=headers)
    assert add2.status_code == 200
    assert add2.json()["total_cents"] == 32700

    # Update quantity to 3
    upd = await client.put(f"/api/cart/items/{p2}", json={"quantity": 3}, headers=headers)
    assert upd.status_code == 200
    assert upd.json()["total_cents"] == 25800 + 3 * 6900

    # Setting quantity=0 removes item
    zero = await client.put(f"/api/cart/items/{p2}", json={"quantity": 0}, headers=headers)
    assert zero.status_code == 200
    assert len(zero.json()["items"]) == 1
    assert zero.json()["total_cents"] == 25800

    # Remove p1 via DELETE /api/cart/items/{product_id}
    rem = await client.delete(f"/api/cart/items/{p1}", headers=headers)
    assert rem.status_code == 200
    assert rem.json()["items"] == []

    # Add again and clear cart
    await client.post("/api/cart/items", json={"product_id": p1, "quantity": 1}, headers=headers)
    cleared = await client.delete("/api/cart", headers=headers)
    assert cleared.status_code == 204
    assert await get_redis_client().exists(f"cart:{user_id}") == 0


@pytest.mark.asyncio
async def test_concurrent_cart_adds_are_atomic(client: AsyncClient) -> None:
    await seed_catalog(get_session_factory())
    _, token = await _register_customer(client, "cart-concurrent@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    p1 = str(product_id_for_sku("SHOP-001"))

    async def add_items(qty: int):
        return await client.post(
            "/api/cart/items",
            json={"product_id": p1, "quantity": qty},
            headers=headers,
        )

    # 10 concurrent adds of quantity=1 must sum cleanly to 10 (no lost updates)
    responses = await asyncio.gather(*(add_items(1) for _ in range(10)))
    assert all(r.status_code == 200 for r in responses)

    final_cart = await client.get("/api/cart", headers=headers)
    assert final_cart.status_code == 200
    items = final_cart.json()["items"]
    assert len(items) == 1
    assert items[0]["product_id"] == p1
    assert items[0]["quantity"] == 10
    assert final_cart.json()["total_cents"] == 10 * 12900


@pytest.mark.asyncio
async def test_cart_rejects_unknown_or_inactive_product(client: AsyncClient) -> None:
    _, token = await _register_customer(client, "cart-missing@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    missing = await client.post(
        "/api/cart/items",
        json={"product_id": str(uuid.uuid4()), "quantity": 1},
        headers=headers,
    )
    assert missing.status_code == 404

    # Inactive product also returns 404
    inactive_pid = uuid.uuid4()
    async with get_session_factory()() as session:
        session.add(
            Product(
                id=inactive_pid,
                sku="INACTIVE-1",
                name="Discontinued",
                price_cents=1000,
                active=False,
            )
        )
        await session.commit()

    inactive_resp = await client.post(
        "/api/cart/items",
        json={"product_id": str(inactive_pid), "quantity": 1},
        headers=headers,
    )
    assert inactive_resp.status_code == 404
