import os
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://postgres:test@127.0.0.1:5432/order_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-key-for-order-tests")
os.environ.setdefault("CATALOG_BASE_URL", "http://catalog.test")
os.environ.setdefault("INVENTORY_BASE_URL", "http://inventory.test")
os.environ.setdefault("SQS_QUEUE_URL", "http://127.0.0.1:9324/000000000000/order-test-queue")
os.environ.setdefault("SQS_ENDPOINT_URL", "http://127.0.0.1:9324")
os.environ.setdefault("RECOVERY_ENABLED", "false")

from app.config import Settings, get_settings
from app.main import create_app


def test_settings_require_jwt_secret_and_stuck_timeout_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://postgres:test@127.0.0.1:5432/order_test")
    monkeypatch.setenv("CATALOG_BASE_URL", "http://catalog.test")
    monkeypatch.setenv("INVENTORY_BASE_URL", "http://inventory.test")
    monkeypatch.setenv("SQS_QUEUE_URL", "http://127.0.0.1:9324/000000000000/order-test-queue")
    monkeypatch.delenv("JWT_SECRET", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "valid-secret")
    monkeypatch.setenv("ORDER_STUCK_TIMEOUT_SECONDS", "15")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.asyncio
async def test_health_live_ready_and_order_metrics() -> None:
    get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            live = await client.get("/health/live", headers={"X-Request-ID": "ord-req-1"})
            ready_ok = await client.get("/health/ready")
            with patch("app.main.check_db_ready", new=AsyncMock(return_value=False)):
                ready_fail = await client.get("/health/ready")
            metrics = await client.get("/metrics")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert live.headers["X-Request-ID"] == "ord-req-1"

    assert ready_ok.status_code == 200
    assert ready_ok.json() == {"status": "ready", "postgres": True}
    assert ready_fail.status_code == 503
    assert ready_fail.json() == {"status": "not_ready", "postgres": False}

    assert metrics.status_code == 200
    assert "http_requests_total" in metrics.text
    assert "order_payment_failures_total" in metrics.text
    assert "order_checkout_duration_seconds" in metrics.text
