import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from app.config import get_settings
from app.main import create_app
from app.models import EventStatus, OrderStatus, PaymentStatus, StockStatus
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import (
    QUEUE_URL,
    TEST_DB,
    TEST_JWT_SECRET,
    TEST_SQS_ENDPOINT,
    drain_sqs_queue,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG_DIR = REPO_ROOT / "services" / "catalog"
INVENTORY_DIR = REPO_ROOT / "services" / "inventory"

CATALOG_DB_URL = os.getenv(
    "TEST_CATALOG_DATABASE_URL",
    "postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test",
)
INVENTORY_DB_URL = os.getenv(
    "TEST_INVENTORY_DATABASE_URL",
    "postgresql+asyncpg://postgres:test@127.0.0.1:5432/shop_test",
)
CATALOG_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6379/1")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _service_python(service_dir: Path) -> str:
    venv_py = service_dir / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return str(venv_py)
    unix_py = service_dir / ".venv" / "bin" / "python"
    if unix_py.exists():
        return str(unix_py)
    return sys.executable


async def _wait_for_ready(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient(timeout=1.5) as client:
        while time.monotonic() < deadline:
            try:
                resp = await client.get(f"{base_url}/health/ready")
                if resp.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.2)
    raise TimeoutError(f"Service at {base_url} did not become ready within {timeout}s")


@pytest.mark.asyncio
async def test_e2e_real_catalog_inventory_and_order_together(
    clean_state: None,
    monkeypatch: pytest.MonkeyPatch,
    sqs_test_client,
) -> None:
    """Spin up real catalog + inventory services alongside order and verify full checkout E2E."""
    cat_port = _free_port()
    inv_port = _free_port()
    ord_port = _free_port()

    cat_url = f"http://127.0.0.1:{cat_port}"
    inv_url = f"http://127.0.0.1:{inv_port}"
    ord_url = f"http://127.0.0.1:{ord_port}"

    cat_py = _service_python(CATALOG_DIR)
    inv_py = _service_python(INVENTORY_DIR)

    cat_env = {
        **os.environ,
        "DATABASE_URL": CATALOG_DB_URL,
        "DB_SCHEMA": "catalog",
        "REDIS_URL": CATALOG_REDIS_URL,
        "JWT_SECRET": TEST_JWT_SECRET,
        "PORT": str(cat_port),
    }
    inv_env = {
        **os.environ,
        "DATABASE_URL": INVENTORY_DB_URL,
        "DB_SCHEMA": "inventory",
        "INTERNAL_API_TOKEN": "e2e-internal-token",
        "PORT": str(inv_port),
    }

    # Ensure clean schemas + migrations + deterministic uuid5 seeds for catalog and inventory
    cat_engine = create_async_engine(CATALOG_DB_URL)
    async with cat_engine.begin() as conn:
        await conn.execute(text("TRUNCATE TABLE catalog.products, catalog.users CASCADE"))
    await cat_engine.dispose()

    inv_engine = create_async_engine(INVENTORY_DB_URL)
    async with inv_engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE inventory.reservation_items, inventory.reservations, inventory.stock_items CASCADE"
            )
        )
    await inv_engine.dispose()

    subprocess.run([cat_py, "-m", "alembic", "upgrade", "head"], cwd=CATALOG_DIR, env=cat_env, check=True)
    subprocess.run([cat_py, "-m", "app.seed"], cwd=CATALOG_DIR, env=cat_env, check=True)
    subprocess.run([inv_py, "-m", "alembic", "upgrade", "head"], cwd=INVENTORY_DIR, env=inv_env, check=True)
    subprocess.run([inv_py, "-m", "app.seed"], cwd=INVENTORY_DIR, env=inv_env, check=True)

    cat_proc = subprocess.Popen(
        [cat_py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(cat_port)],
        cwd=CATALOG_DIR,
        env=cat_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    inv_proc = subprocess.Popen(
        [inv_py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(inv_port)],
        cwd=INVENTORY_DIR,
        env=inv_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    monkeypatch.setenv("DATABASE_URL", TEST_DB)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("CATALOG_BASE_URL", cat_url)
    monkeypatch.setenv("INVENTORY_BASE_URL", inv_url)
    monkeypatch.setenv("INTERNAL_API_TOKEN", "e2e-internal-token")
    monkeypatch.setenv("SQS_QUEUE_URL", QUEUE_URL)
    monkeypatch.setenv("SQS_ENDPOINT_URL", TEST_SQS_ENDPOINT)
    monkeypatch.setenv("PAYMENT_FAILURE_RATE", "0.0")
    monkeypatch.setenv("RECOVERY_ENABLED", "false")
    get_settings.cache_clear()

    ord_app = create_app()
    ord_server = None
    ord_task = None

    try:
        await asyncio.gather(_wait_for_ready(cat_url), _wait_for_ready(inv_url))

        import uvicorn

        config = uvicorn.Config(ord_app, host="127.0.0.1", port=ord_port, log_level="warning")
        ord_server = uvicorn.Server(config)
        ord_task = asyncio.create_task(ord_server.serve())
        await _wait_for_ready(ord_url)

        async with httpx.AsyncClient(timeout=10.0) as client:
            # 1. Register user via catalog
            reg = await client.post(
                f"{cat_url}/api/auth/register",
                json={
                    "email": "e2e-buyer@example.com",
                    "password": "E2EPassword123!",
                    "full_name": "E2E Buyer",
                },
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            auth_headers = {"Authorization": f"Bearer {token}"}

            # 2. Fetch seeded products from catalog (SHOP-001)
            prod_resp = await client.get(f"{cat_url}/api/products")
            assert prod_resp.status_code == 200
            products = {p["sku"]: p for p in prod_resp.json()["items"]}
            shop_001 = products["SHOP-001"]
            assert UUID(shop_001["id"]) == UUID("8856913a-f78c-5491-b649-40c2f02b412d")

            # 3. Add SHOP-001 to cart in catalog (Redis)
            cart_add = await client.post(
                f"{cat_url}/api/cart/items",
                json={"product_id": shop_001["id"], "quantity": 2},
                headers=auth_headers,
            )
            assert cart_add.status_code == 200
            assert cart_add.json()["total_cents"] == 2 * shop_001["price_cents"]

            # 4. Checkout via order service
            checkout = await client.post(
                f"{ord_url}/api/orders",
                json={"items": [{"product_id": shop_001["id"], "quantity": 2}]},
                headers={**auth_headers, "Idempotency-Key": "e2e-checkout-1"},
            )
            assert checkout.status_code == 201
            order_data = checkout.json()
            assert order_data["status"] == OrderStatus.CONFIRMED
            assert order_data["payment_status"] == PaymentStatus.SUCCEEDED
            assert order_data["stock_status"] == StockStatus.COMMITTED
            assert order_data["event_status"] == EventStatus.PUBLISHED
            assert order_data["total_amount_cents"] == 2 * shop_001["price_cents"]

            # 5. Clear cart (as frontend does only on CONFIRMED)
            clear_resp = await client.delete(f"{cat_url}/api/cart", headers=auth_headers)
            assert clear_resp.status_code == 204

            # 6. Verify inventory deducted and committed (50 -> 48 available, 0 reserved)
            inv_stock = await client.get(
                f"{inv_url}/internal/inventory/stock/{shop_001['id']}",
                headers={"X-Internal-Token": "e2e-internal-token"},
            )
            assert inv_stock.status_code == 200
            assert inv_stock.json()["available"] == 48
            assert inv_stock.json()["reserved"] == 0

            # 7. Verify ORDER_CONFIRMED arrived in real ElasticMQ
            msgs = drain_sqs_queue(sqs_test_client)
            assert len(msgs) == 1
            event = json.loads(msgs[0]["Body"])
            assert event["event_type"] == "ORDER_CONFIRMED"
            assert event["data"]["order_id"] == order_data["id"]
            assert event["data"]["total_amount_cents"] == 25800
    finally:
        if ord_server is not None:
            ord_server.should_exit = True
        if ord_task is not None:
            await ord_task
        for proc in (cat_proc, inv_proc):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        get_settings.cache_clear()
