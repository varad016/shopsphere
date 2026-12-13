import os
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/1")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-key-for-catalog-tests")

from app.config import Settings, get_settings
from app.main import create_app


def test_settings_require_non_empty_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/1")
    monkeypatch.delenv("JWT_SECRET", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)

    monkeypatch.setenv("JWT_SECRET", "   ")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_accept_redis_and_rediss_schemes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test")
    monkeypatch.setenv("JWT_SECRET", "valid-secret")

    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    s1 = Settings(_env_file=None)
    assert s1.redis_url == "redis://redis:6379/0"

    monkeypatch.setenv("REDIS_URL", "rediss://user:pass@redis:6380/0")
    s2 = Settings(_env_file=None)
    assert s2.redis_url == "rediss://user:pass@redis:6380/0"

    monkeypatch.setenv("REDIS_URL", "http://bad:6379/0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.asyncio
async def test_health_live_ready_and_metrics() -> None:
    get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            live = await client.get("/health/live", headers={"X-Request-ID": "cat-req-1"})
            ready = await client.get("/health/ready")
            metrics = await client.get("/metrics")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert live.headers["X-Request-ID"] == "cat-req-1"

    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "postgres": True, "redis": True}

    assert metrics.status_code == 200
    assert "http_requests_total" in metrics.text
    assert "http_request_duration_seconds" in metrics.text


@pytest.mark.asyncio
async def test_health_ready_returns_503_only_on_postgres_down_and_reports_redis_status() -> None:
    get_settings.cache_clear()
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        with (
            patch("app.main.check_db_ready", new=AsyncMock(return_value=True)),
            patch("app.main.check_redis_ready", new=AsyncMock(return_value=True)),
        ):
            r_both_up = await client.get("/health/ready")

        with (
            patch("app.main.check_db_ready", new=AsyncMock(return_value=True)),
            patch("app.main.check_redis_ready", new=AsyncMock(return_value=False)),
        ):
            r_redis_down = await client.get("/health/ready")

        with (
            patch("app.main.check_db_ready", new=AsyncMock(return_value=False)),
            patch("app.main.check_redis_ready", new=AsyncMock(return_value=True)),
        ):
            r_pg_down = await client.get("/health/ready")

    assert r_both_up.status_code == 200
    assert r_both_up.json() == {"status": "ready", "postgres": True, "redis": True}

    assert r_redis_down.status_code == 200
    assert r_redis_down.json() == {"status": "degraded", "postgres": True, "redis": False}

    assert r_pg_down.status_code == 503
    assert r_pg_down.json() == {"status": "not_ready", "postgres": False, "redis": True}
