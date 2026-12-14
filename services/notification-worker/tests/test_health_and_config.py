import os
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:test@127.0.0.1:5432/notification_test",
)
os.environ.setdefault("SQS_QUEUE_URL", "http://127.0.0.1:9324/000000000000/notif-test-queue")
os.environ.setdefault("SQS_ENDPOINT_URL", "http://127.0.0.1:9324")
os.environ.setdefault("CONSUMER_ENABLED", "false")

from app.config import get_settings
from app.main import create_app


@pytest.mark.asyncio
async def test_health_live_ready_and_metrics() -> None:
    get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            live = await client.get("/health/live", headers={"X-Request-ID": "notif-req-1"})
            ready_ok = await client.get("/health/ready")
            with patch("app.main.check_db_ready", new=AsyncMock(return_value=False)):
                ready_fail = await client.get("/health/ready")
            metrics = await client.get("/metrics")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert live.headers["X-Request-ID"] == "notif-req-1"

    assert ready_ok.status_code == 200
    assert ready_ok.json() == {"status": "ready", "postgres": True, "consumer": True}

    assert ready_fail.status_code == 503
    assert ready_fail.json() == {"status": "not_ready", "postgres": False, "consumer": True}

    assert metrics.status_code == 200
    assert "notification_messages_processed_total" in metrics.text
    assert "notification_messages_failed_total" in metrics.text
    assert "notification_messages_duplicate_total" in metrics.text
