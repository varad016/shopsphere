import asyncio
import json
import uuid

import httpx
import pytest
from app.clients import ServiceHttpClient, UpstreamUnavailableError
from app.config import get_settings
from app.models import Order, OrderItem, OrderStatus
from app.schemas import MAX_ORDER_ITEMS, CreateOrderRequest, OrderItemIn
from app.sqs import SqsPublisher
from pydantic import ValidationError

from tests.conftest import drain_sqs_queue


def test_order_items_limit_and_deduplication() -> None:
    p1 = uuid.uuid4()
    req = CreateOrderRequest(
        items=[
            OrderItemIn(product_id=p1, quantity=2),
            OrderItemIn(product_id=p1, quantity=3),
        ]
    )
    assert len(req.items) == 1
    assert req.items[0].quantity == 5

    # Exactly 20 distinct items is valid
    twenty = CreateOrderRequest(
        items=[OrderItemIn(product_id=uuid.uuid4(), quantity=1) for _ in range(MAX_ORDER_ITEMS)]
    )
    assert len(twenty.items) == MAX_ORDER_ITEMS

    # 21 distinct items must fail validation
    with pytest.raises(ValidationError):
        CreateOrderRequest(
            items=[
                OrderItemIn(product_id=uuid.uuid4(), quantity=1)
                for _ in range(MAX_ORDER_ITEMS + 1)
            ]
        )


@pytest.mark.asyncio
async def test_http_client_retries_5xx_not_4xx_and_enforces_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_TIMEOUT_SECONDS", "1.0")
    monkeypatch.setenv("HTTP_MAX_RETRIES", "2")
    monkeypatch.setenv("HTTP_BACKOFF_BASE_SECONDS", "0.01")
    monkeypatch.setenv("CATALOG_FETCH_DEADLINE_SECONDS", "0.15")
    get_settings.cache_clear()
    settings = get_settings()

    calls = {"5xx": 0, "4xx": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/retry-ok"):
            calls["5xx"] += 1
            if calls["5xx"] < 3:
                return httpx.Response(503, json={"detail": "busy"})
            return httpx.Response(
                200,
                json={
                    "id": str(uuid.uuid4()),
                    "name": "Mouse",
                    "price_cents": 5000,
                    "currency": "USD",
                    "active": True,
                },
            )
        if "/api/products/" in request.url.path and "slow" not in request.url.path:
            calls["4xx"] += 1
            return httpx.Response(404, json={"detail": "missing"})
        return httpx.Response(200)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as raw_client:
        svc = ServiceHttpClient(settings, http_client=raw_client)
        # Retry succeeds on 3rd attempt
        resp = await svc._request_with_retry("catalog", "GET", "http://catalog.test/retry-ok")
        assert resp.status_code == 200
        assert calls["5xx"] == 3

        # 4xx does NOT retry
        resp_404 = await svc._request_with_retry(
            "catalog",
            "GET",
            f"http://catalog.test/api/products/{uuid.uuid4()}",
        )
        assert resp_404.status_code == 404
        assert calls["4xx"] == 1

    # Deadline test with slow transport
    async def slow_handler(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow_handler)) as slow_raw:
        svc_slow = ServiceHttpClient(settings, http_client=slow_raw)
        with pytest.raises(UpstreamUnavailableError):
            await svc_slow.fetch_products_concurrently([uuid.uuid4()])

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_sqs_publisher_sends_off_event_loop_to_elasticmq(
    clean_state: None,
    sqs_test_client,
) -> None:
    order = Order(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        idempotency_key="sqs-unit-1",
        request_hash="hash",
        status=OrderStatus.CONFIRMED,
        total_amount_cents=12900,
        currency="USD",
        event_id=uuid.uuid4(),
    )
    order.items.append(
        OrderItem(
            product_id=uuid.uuid4(),
            product_name="Keyboard",
            unit_price_cents=12900,
            quantity=1,
            line_total_cents=12900,
        )
    )

    publisher = SqsPublisher()
    ok = await publisher.publish_order_event(order, request_id="req-sqs-1")
    assert ok is True

    messages = drain_sqs_queue(sqs_test_client)
    assert len(messages) == 1
    body = json.loads(messages[0]["Body"])
    assert body["event_type"] == "ORDER_CONFIRMED"
    assert body["event_id"] == str(order.event_id)
    assert body["request_id"] == "req-sqs-1"
    assert body["data"]["order_id"] == str(order.id)
