import os
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from app.main import create_app


@pytest.mark.asyncio
async def test_health_live() -> None:
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/health/live", headers={"X-Request-ID": "req-123"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers["X-Request-ID"] == "req-123"


@pytest.mark.asyncio
async def test_health_ready_ok_and_fail() -> None:
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        with patch("app.main.check_db_ready", new=AsyncMock(return_value=True)):
            resp_ok = await client.get("/health/ready")
        with patch("app.main.check_db_ready", new=AsyncMock(return_value=False)):
            resp_fail = await client.get("/health/ready")

    assert resp_ok.status_code == 200
    assert resp_ok.json() == {"status": "ready"}
    assert resp_fail.status_code == 503
    assert resp_fail.json() == {"status": "not_ready"}


@pytest.mark.asyncio
async def test_metrics_endpoint() -> None:
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.get("/health/live")
        resp = await client.get("/metrics")

    assert resp.status_code == 200
    assert "http_requests_total" in resp.text
    assert "http_request_duration_seconds" in resp.text
