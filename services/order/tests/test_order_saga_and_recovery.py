import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update

from app.clients import ServiceHttpClient
from app.config import get_settings
from app.db import get_session_factory
from app.main import create_app
from app.models import (
    EventStatus,
    Order,
    OrderItem,
    OrderStatus,
    PaymentStatus,
    StockStatus,
    utc_now,
)
from app.recovery import recover_once
from app.sqs import SqsPublisher, get_sqs_client
from tests.conftest import TEST_JWT_SECRET, drain_sqs_queue


def _make_jwt(user_id: uuid.UUID, email: str = "buyer@example.com", role: str = "customer") -> str:
    now = utc_now()
    return jwt.encode(
        {
            "sub": str(user_id),
            "email": email,
            "role": role,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=30)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )


class MockDownstreamTracker:
    """In-memory mock transport for catalog & inventory used in unit/saga failure tests."""

    def __init__(self, products: dict[str, dict], fail_reserve: bool = False) -> None:
        self.products = products
        self.fail_reserve = fail_reserve
        self.reserve_calls: list[dict] = []
        self.commit_calls: list[dict] = []
        self.release_calls: list[dict] = []

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.startswith("/api/products/"):
                pid = path.rsplit("/", 1)[-1]
                prod = self.products.get(pid)
                if not prod:
                    return httpx.Response(404, json={"detail": "Product not found"})
                return httpx.Response(200, json=prod)

            body = json.loads(request.content.decode("utf-8")) if request.content else {}
            if path == "/internal/inventory/reserve":
                self.reserve_calls.append(body)
                if self.fail_reserve:
                    return httpx.Response(
                        409,
                        json={
                            "detail": "Insufficient stock",
                            "product_id": body["items"][0]["product_id"],
                            "requested": body["items"][0]["quantity"],
                            "available": 0,
                        },
                    )
                return httpx.Response(
                    200,
                    json={"order_id": body["order_id"], "status": "RESERVED", "items": body["items"]},
                )

            if path == "/internal/inventory/commit":
                self.commit_calls.append(body)
                return httpx.Response(200, json={"order_id": body["order_id"], "status": "COMMITTED"})

            if path == "/internal/inventory/release":
                self.release_calls.append(body)
                return httpx.Response(200, json={"order_id": body["order_id"], "status": "RELEASED"})

            return httpx.Response(404)

        return httpx.MockTransport(handler)


@pytest.fixture
async def order_client(clean_state: None) -> AsyncIterator[tuple[AsyncClient, MockDownstreamTracker]]:
    pid = str(uuid.uuid4())
    tracker = MockDownstreamTracker(
        products={
            pid: {
                "id": pid,
                "name": "Mechanical Keyboard",
                "price_cents": 12900,
                "currency": "USD",
                "active": True,
            }
        }
    )
    tracker.default_pid = pid  # type: ignore[attr-defined]

    app = create_app()
    async with app.router.lifespan_context(app):
        await app.state.service_client.close()
        raw_http = httpx.AsyncClient(transport=tracker.transport())
        app.state.service_client = ServiceHttpClient(get_settings(), http_client=raw_http)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, tracker
        await raw_http.aclose()


@pytest.mark.asyncio
async def test_concurrent_duplicate_idempotency_key_creates_single_order(
    order_client: tuple[AsyncClient, MockDownstreamTracker],
    sqs_test_client,
) -> None:
    client, tracker = order_client
    uid = uuid.uuid4()
    token = _make_jwt(uid)
    pid = tracker.default_pid  # type: ignore[attr-defined]

    # Missing Idempotency-Key -> 400
    no_key = await client.post(
        "/api/orders",
        json={"items": [{"product_id": pid, "quantity": 1}]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert no_key.status_code == 400

    # Concurrent requests with same Idempotency-Key
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "idem-concurrent-1"}
    payload = {"items": [{"product_id": pid, "quantity": 2}]}

    responses = await asyncio.gather(
        *(client.post("/api/orders", json=payload, headers=headers) for _ in range(5))
    )
    assert all(r.status_code in (200, 201) for r in responses)
    order_ids = {r.json()["id"] for r in responses}
    assert len(order_ids) == 1

    # DB must contain strictly 1 order row
    async with get_session_factory()() as session:
        count = int((await session.execute(select(func.count()).select_from(Order))).scalar_one())
        assert count == 1

    # Different payload with same Idempotency-Key -> 409
    conflict = await client.post(
        "/api/orders",
        json={"items": [{"product_id": pid, "quantity": 3}]},
        headers=headers,
    )
    assert conflict.status_code == 409

    # Order history & detail scoped to user
    hist = await client.get("/api/orders", headers={"Authorization": f"Bearer {token}"})
    assert hist.status_code == 200
    assert hist.json()["total"] == 1

    other_token = _make_jwt(uuid.uuid4())
    other_detail = await client.get(
        f"/api/orders/{next(iter(order_ids))}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert other_detail.status_code == 404

    msgs = drain_sqs_queue(sqs_test_client)
    assert len(msgs) >= 1


@pytest.mark.asyncio
async def test_payment_failure_releases_stock_and_records_metrics(
    clean_state: None,
    monkeypatch: pytest.MonkeyPatch,
    sqs_test_client,
) -> None:
    monkeypatch.setenv("PAYMENT_FAILURE_RATE", "1.0")
    get_settings.cache_clear()

    pid = str(uuid.uuid4())
    tracker = MockDownstreamTracker(
        products={
            pid: {
                "id": pid,
                "name": "Mouse",
                "price_cents": 6900,
                "currency": "USD",
                "active": True,
            }
        }
    )

    app = create_app()
    async with app.router.lifespan_context(app):
        await app.state.service_client.close()
        raw_http = httpx.AsyncClient(transport=tracker.transport())
        app.state.service_client = ServiceHttpClient(get_settings(), http_client=raw_http)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            token = _make_jwt(uuid.uuid4())
            resp = await client.post(
                "/api/orders",
                json={"items": [{"product_id": pid, "quantity": 2}]},
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "pay-fail-1"},
            )
            metrics_resp = await client.get("/metrics")
        await raw_http.aclose()

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == OrderStatus.FAILED
    assert body["payment_status"] == PaymentStatus.FAILED
    assert body["stock_status"] == StockStatus.RELEASED
    assert body["event_status"] == EventStatus.PUBLISHED
    assert body["failure_reason"] == "payment_failed"

    assert len(tracker.reserve_calls) == 1
    assert len(tracker.release_calls) == 1
    assert len(tracker.commit_calls) == 0
    assert "order_payment_failures_total" in metrics_resp.text

    msgs = drain_sqs_queue(sqs_test_client)
    assert len(msgs) == 1
    ev = json.loads(msgs[0]["Body"])
    assert ev["event_type"] == "ORDER_FAILED"
    assert ev["data"]["failure_reason"] == "payment_failed"


@pytest.mark.asyncio
async def test_recovery_racing_live_checkout_wins_conditionally(
    clean_state: None,
) -> None:
    """When recovery marks a stuck PENDING order FAILED first, live checkout aborts commit/SQS."""
    pid = str(uuid.uuid4())
    tracker = MockDownstreamTracker(
        products={
            pid: {
                "id": pid,
                "name": "Headphones",
                "price_cents": 24900,
                "currency": "USD",
                "active": True,
            }
        }
    )

    settings = get_settings()
    app = create_app()
    async with app.router.lifespan_context(app):
        await app.state.service_client.close()
        raw_http = httpx.AsyncClient(transport=tracker.transport())
        svc_client = ServiceHttpClient(settings, http_client=raw_http)
        app.state.service_client = svc_client

        async def slow_payment_raced(_settings) -> bool:
            # Backdate PENDING order so recovery sees it as stuck, then run recovery mid-saga
            factory = get_session_factory()
            async with factory() as s:
                await s.execute(
                    update(Order).values(updated_at=utc_now() - timedelta(seconds=300))
                )
                await s.commit()
            await recover_once(factory, svc_client, app.state.sqs_publisher, settings)
            return True  # Live payment succeeds AFTER recovery already marked FAILED

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            token = _make_jwt(uuid.uuid4())
            with patch("app.saga.simulate_payment", side_effect=slow_payment_raced):
                resp = await client.post(
                    "/api/orders",
                    json={"items": [{"product_id": pid, "quantity": 1}]},
                    headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "race-1"},
                )
        await raw_http.aclose()

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == OrderStatus.FAILED
    assert body["failure_reason"] == "saga_timeout_recovered"
    assert body["stock_status"] == StockStatus.RELEASED
    # Live checkout lost conditional UPDATE WHERE status='PENDING', so commit was NEVER called
    assert len(tracker.commit_calls) == 0
    assert len(tracker.release_calls) == 1


@pytest.mark.asyncio
async def test_sqs_down_then_republished_by_multi_replica_recovery(
    clean_state: None,
    monkeypatch: pytest.MonkeyPatch,
    sqs_test_client,
) -> None:
    """Confirmed order when SQS is down stays CONFIRMED with PENDING event, then recovers."""
    pid = str(uuid.uuid4())
    tracker = MockDownstreamTracker(
        products={
            pid: {
                "id": pid,
                "name": "Monitor",
                "price_cents": 39900,
                "currency": "USD",
                "active": True,
            }
        }
    )

    # Point SQS_ENDPOINT_URL at an unreachable port during checkout
    monkeypatch.setenv("SQS_ENDPOINT_URL", "http://127.0.0.1:19324")
    get_settings.cache_clear()
    get_sqs_client.cache_clear()

    app = create_app()
    async with app.router.lifespan_context(app):
        await app.state.service_client.close()
        raw_http = httpx.AsyncClient(transport=tracker.transport())
        app.state.service_client = ServiceHttpClient(get_settings(), http_client=raw_http)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            token = _make_jwt(uuid.uuid4())
            resp = await client.post(
                "/api/orders",
                json={"items": [{"product_id": pid, "quantity": 1}]},
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "sqs-down-1"},
            )
        await raw_http.aclose()

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == OrderStatus.CONFIRMED
    assert body["stock_status"] == StockStatus.COMMITTED
    assert body["event_status"] == EventStatus.PENDING
    assert drain_sqs_queue(sqs_test_client) == []

    # Restore ElasticMQ endpoint and run two concurrent recovery replicas
    monkeypatch.setenv("SQS_ENDPOINT_URL", "http://127.0.0.1:9324")
    get_settings.cache_clear()
    get_sqs_client.cache_clear()

    settings = get_settings()
    factory = get_session_factory()
    async with httpx.AsyncClient(transport=tracker.transport()) as raw_http2:
        svc = ServiceHttpClient(settings, http_client=raw_http2)
        pub = SqsPublisher()
        r1, r2 = await asyncio.gather(
            recover_once(factory, svc, pub, settings),
            recover_once(factory, svc, pub, settings),
        )

    # Strictly 1 replica published the event across both concurrent sweeps
    assert r1["events_published"] + r2["events_published"] == 1

    msgs = drain_sqs_queue(sqs_test_client)
    assert len(msgs) == 1
    ev = json.loads(msgs[0]["Body"])
    assert ev["event_type"] == "ORDER_CONFIRMED"
    assert ev["data"]["order_id"] == body["id"]

    async with factory() as session:
        refreshed = (
            await session.execute(select(Order).where(Order.id == uuid.UUID(body["id"])))
        ).scalar_one()
        assert refreshed.event_status == EventStatus.PUBLISHED


@pytest.mark.asyncio
async def test_insufficient_stock_marks_failed_none_stock_and_publishes_order_failed(
    clean_state: None,
    sqs_test_client,
) -> None:
    pid = str(uuid.uuid4())
    tracker = MockDownstreamTracker(
        products={
            pid: {
                "id": pid,
                "name": "Keyboard",
                "price_cents": 12900,
                "currency": "USD",
                "active": True,
            }
        },
        fail_reserve=True,
    )

    app = create_app()
    async with app.router.lifespan_context(app):
        await app.state.service_client.close()
        raw_http = httpx.AsyncClient(transport=tracker.transport())
        app.state.service_client = ServiceHttpClient(get_settings(), http_client=raw_http)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            token = _make_jwt(uuid.uuid4())
            resp = await client.post(
                "/api/orders",
                json={"items": [{"product_id": pid, "quantity": 99}]},
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "insuff-1"},
            )
        await raw_http.aclose()

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == OrderStatus.FAILED
    assert body["stock_status"] == StockStatus.NONE
    assert body["payment_status"] == PaymentStatus.PENDING
    assert body["event_status"] == EventStatus.PUBLISHED
    assert body["failure_reason"] is not None
    assert "insufficient_stock" in body["failure_reason"]

    assert len(tracker.reserve_calls) == 1
    assert len(tracker.commit_calls) == 0
    assert len(tracker.release_calls) == 0

    msgs = drain_sqs_queue(sqs_test_client)
    assert len(msgs) == 1
    ev = json.loads(msgs[0]["Body"])
    assert ev["event_type"] == "ORDER_FAILED"
    assert ev["data"]["order_id"] == body["id"]
    assert "insufficient_stock" in ev["data"]["failure_reason"]
