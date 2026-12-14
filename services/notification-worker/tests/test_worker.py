import asyncio
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.config import get_settings
from app.consumer import poll_and_process_once, process_sqs_message, run_consumer_loop
from app.db import get_session_factory
from app.main import create_app
from app.metrics import (
    NOTIFICATION_MESSAGES_DUPLICATE_TOTAL,
    NOTIFICATION_MESSAGES_FAILED_TOTAL,
    NOTIFICATION_MESSAGES_PROCESSED_TOTAL,
)
from app.models import ProcessedEvent
from tests.conftest import DLQ_URL, MAIN_QUEUE_URL, drain_queue


def _make_event_payload(
    *,
    event_id: uuid.UUID | None = None,
    event_type: str = "ORDER_CONFIRMED",
    order_id: uuid.UUID | None = None,
    status: str = "CONFIRMED",
    failure_reason: str | None = None,
) -> dict:
    return {
        "event_id": str(event_id or uuid.uuid4()),
        "event_type": event_type,
        "occurred_at": "2026-12-14T12:00:00Z",
        "request_id": "req-notif-test",
        "data": {
            "order_id": str(order_id or uuid.uuid4()),
            "user_id": str(uuid.uuid4()),
            "status": status,
            "total_amount_cents": 25800,
            "currency": "USD",
            "failure_reason": failure_reason,
            "items": [],
        },
    }


def _metric_value(counter, **labels) -> float:
    return counter.labels(**labels)._value.get()


@pytest.mark.asyncio
async def test_processes_confirmed_and_failed_order_events(
    clean_state: None,
    sqs_test_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQS_WAIT_TIME_SECONDS", "0")
    get_settings.cache_clear()
    settings = get_settings()
    factory = get_session_factory()

    confirmed_before = _metric_value(
        NOTIFICATION_MESSAGES_PROCESSED_TOTAL, event_type="ORDER_CONFIRMED"
    )
    failed_ev_before = _metric_value(
        NOTIFICATION_MESSAGES_PROCESSED_TOTAL, event_type="ORDER_FAILED"
    )

    ev1 = _make_event_payload(event_type="ORDER_CONFIRMED", status="CONFIRMED")
    ev2 = _make_event_payload(
        event_type="ORDER_FAILED", status="FAILED", failure_reason="payment_failed"
    )
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(ev1))
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(ev2))

    totals = {"processed": 0, "duplicate": 0, "failed": 0}
    for _ in range(5):
        res = await poll_and_process_once(factory, settings)
        for k in totals:
            totals[k] += res[k]
        if totals["processed"] == 2:
            break

    assert totals == {"processed": 2, "duplicate": 0, "failed": 0}
    assert (
        _metric_value(NOTIFICATION_MESSAGES_PROCESSED_TOTAL, event_type="ORDER_CONFIRMED")
        == confirmed_before + 1
    )
    assert (
        _metric_value(NOTIFICATION_MESSAGES_PROCESSED_TOTAL, event_type="ORDER_FAILED")
        == failed_ev_before + 1
    )

    async with factory() as session:
        count = int((await session.execute(select(func.count()).select_from(ProcessedEvent))).scalar_one())
        assert count == 2

    # Main queue must be empty (messages deleted after DB commit)
    assert drain_queue(sqs_test_client, MAIN_QUEUE_URL) == []


@pytest.mark.asyncio
async def test_duplicate_delivery_and_multi_replica_concurrency(
    clean_state: None,
    sqs_test_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQS_WAIT_TIME_SECONDS", "0")
    get_settings.cache_clear()
    settings = get_settings()
    factory = get_session_factory()

    proc_before = _metric_value(
        NOTIFICATION_MESSAGES_PROCESSED_TOTAL, event_type="ORDER_CONFIRMED"
    )
    dup_before = _metric_value(
        NOTIFICATION_MESSAGES_DUPLICATE_TOTAL, event_type="ORDER_CONFIRMED"
    )

    shared_event_id = uuid.uuid4()
    payload = _make_event_payload(event_id=shared_event_id, event_type="ORDER_CONFIRMED")

    # Deliver duplicate copies concurrently across two worker replicas
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(payload))
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(payload))

    r1, r2 = await asyncio.gather(
        poll_and_process_once(factory, settings),
        poll_and_process_once(factory, settings),
    )

    # Also send a 3rd duplicate sequentially to cover sequential duplicate receipt
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(payload))
    r3 = await poll_and_process_once(factory, settings)

    assert r1["processed"] + r2["processed"] + r3["processed"] == 1
    assert r1["duplicate"] + r2["duplicate"] + r3["duplicate"] == 2
    assert r1["failed"] + r2["failed"] + r3["failed"] == 0

    assert (
        _metric_value(NOTIFICATION_MESSAGES_PROCESSED_TOTAL, event_type="ORDER_CONFIRMED")
        == proc_before + 1
    )
    assert (
        _metric_value(NOTIFICATION_MESSAGES_DUPLICATE_TOTAL, event_type="ORDER_CONFIRMED")
        == dup_before + 2
    )

    async with factory() as session:
        rows = (
            await session.execute(
                select(ProcessedEvent).where(ProcessedEvent.event_id == shared_event_id)
            )
        ).scalars().all()
        assert len(rows) == 1

    assert drain_queue(sqs_test_client, MAIN_QUEUE_URL) == []


@pytest.mark.asyncio
async def test_bad_message_not_deleted_and_lands_in_dlq(
    clean_state: None,
    sqs_test_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed message fails processing, stays un-deleted, and ElasticMQ moves it to DLQ."""
    monkeypatch.setenv("SQS_WAIT_TIME_SECONDS", "0")
    get_settings.cache_clear()
    settings = get_settings()
    factory = get_session_factory()

    failed_before = _metric_value(
        NOTIFICATION_MESSAGES_FAILED_TOTAL, reason="invalid_payload"
    )

    bad_body = "{not-valid-json"
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=bad_body)

    # maxReceiveCount=2 with VisibilityTimeout=1s:
    # Receive 1 -> fail (not deleted), wait >1s; Receive 2 -> fail (not deleted), wait >1s;
    # ElasticMQ moves message to DLQ on/after exceeding maxReceiveCount.
    failed_attempts = 0
    dlq_messages: list[dict] = []
    for _ in range(6):
        res = await poll_and_process_once(factory, settings)
        failed_attempts += res["failed"]
        dlq_messages = drain_queue(sqs_test_client, DLQ_URL)
        if dlq_messages:
            break
        await asyncio.sleep(1.2)

    assert failed_attempts >= 2
    assert len(dlq_messages) == 1
    assert dlq_messages[0]["Body"] == bad_body
    assert (
        _metric_value(NOTIFICATION_MESSAGES_FAILED_TOTAL, reason="invalid_payload")
        >= failed_before + 2
    )

    async with factory() as session:
        count = int((await session.execute(select(func.count()).select_from(ProcessedEvent))).scalar_one())
        assert count == 0


@pytest.mark.asyncio
async def test_db_failure_leaves_message_undeleted_and_increments_failed_metric(
    clean_state: None,
) -> None:
    settings = get_settings()
    factory = get_session_factory()
    failed_before = _metric_value(NOTIFICATION_MESSAGES_FAILED_TOTAL, reason="db_error")

    raw_msg = {
        "MessageId": "m-db-err",
        "ReceiptHandle": "rh-db-err",
        "Body": json.dumps(_make_event_payload()),
    }

    with (
        patch("app.consumer._record_event_idempotently", side_effect=RuntimeError("PG down")),
        patch("app.consumer.delete_message", new=AsyncMock()) as mock_delete,
    ):
        outcome = await process_sqs_message(raw_msg, factory, settings)

    assert outcome == "failed"
    mock_delete.assert_not_called()
    assert _metric_value(NOTIFICATION_MESSAGES_FAILED_TOTAL, reason="db_error") == failed_before + 1


@pytest.mark.asyncio
async def test_sigterm_stop_event_finishes_current_message_and_exits(
    clean_state: None,
    sqs_test_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQS_WAIT_TIME_SECONDS", "0")
    get_settings.cache_clear()
    settings = get_settings()
    factory = get_session_factory()

    ev1 = _make_event_payload(event_type="ORDER_CONFIRMED")
    ev2 = _make_event_payload(event_type="ORDER_CONFIRMED")
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(ev1))
    sqs_test_client.send_message(QueueUrl=MAIN_QUEUE_URL, MessageBody=json.dumps(ev2))

    stop_event = asyncio.Event()
    import app.consumer as consumer_mod

    orig_record = consumer_mod._record_event_idempotently

    async def record_and_trigger_sigterm(*args, **kwargs):
        # Simulate SIGTERM arriving while the first message is mid-processing
        stop_event.set()
        await asyncio.sleep(0.05)
        return await orig_record(*args, **kwargs)

    with patch.object(
        consumer_mod,
        "_record_event_idempotently",
        side_effect=record_and_trigger_sigterm,
    ):
        await asyncio.wait_for(
            run_consumer_loop(stop_event, factory, settings),
            timeout=5.0,
        )

    # The in-flight message finished DB commit and SQS deletion before exiting;
    # the second message was left untouched in SQS because stop_event was set.
    async with factory() as session:
        count = int((await session.execute(select(func.count()).select_from(ProcessedEvent))).scalar_one())
        assert count == 1

    # Wait past VisibilityTimeout=1s so the untouched second message becomes visible again
    await asyncio.sleep(1.2)
    remaining = drain_queue(sqs_test_client, MAIN_QUEUE_URL)
    assert len(remaining) == 1

    # Verify /metrics exposes all three notification counters
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        m = await client.get("/metrics")
    assert m.status_code == 200
    assert "notification_messages_processed_total" in m.text
    assert "notification_messages_failed_total" in m.text
    assert "notification_messages_duplicate_total" in m.text
