import os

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
