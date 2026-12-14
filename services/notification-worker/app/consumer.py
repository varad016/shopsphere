import asyncio
import json
import logging
import time
from contextlib import suppress
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.logging_config import request_id_ctx
from app.metrics import (
    NOTIFICATION_MESSAGES_DUPLICATE_TOTAL,
    NOTIFICATION_MESSAGES_FAILED_TOTAL,
    NOTIFICATION_MESSAGES_PROCESSED_TOTAL,
    NOTIFICATION_PROCESSING_DURATION_SECONDS,
)
from app.models import ProcessedEvent
from app.sqs import delete_message, receive_messages

logger = logging.getLogger(__name__)


class OrderEventData(BaseModel):
    """Data section of an order event message."""

    order_id: UUID
    user_id: UUID
    status: str = Field(min_length=1)
    total_amount_cents: int = Field(ge=0)
    currency: str = Field(min_length=1)
    failure_reason: str | None = None


class OrderEventMessage(BaseModel):
    """Canonical SQS order event envelope."""

    event_id: UUID
    event_type: str = Field(min_length=1)
    request_id: str | None = None
    data: OrderEventData


def _extract_request_id(raw_message: dict, parsed_request_id: str | None) -> str:
    if parsed_request_id:
        return parsed_request_id
    attrs = raw_message.get("MessageAttributes") or {}
    req_attr = attrs.get("request_id") or {}
    if isinstance(req_attr, dict) and req_attr.get("StringValue"):
        return str(req_attr["StringValue"])
    return "-"


async def _record_event_idempotently(
    session_factory: async_sessionmaker[AsyncSession],
    event: OrderEventMessage,
    raw_body: str,
    request_id: str,
) -> bool:
    """Insert event_id atomically with ON CONFLICT DO NOTHING. Returns True if newly inserted."""
    stmt = (
        pg_insert(ProcessedEvent)
        .values(
            event_id=event.event_id,
            order_id=event.data.order_id,
            event_type=event.event_type,
            user_id=event.data.user_id,
            request_id=request_id,
            payload_json=raw_body,
        )
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(ProcessedEvent.id)
    )
    async with session_factory() as session:
        try:
            res = await session.execute(stmt)
            inserted_id = res.scalar_one_or_none()
            await session.commit()
            return inserted_id is not None
        except Exception:
            await session.rollback()
            raise


async def process_sqs_message(
    raw_message: dict,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> str:
    """Process one SQS message. Returns 'processed', 'duplicate', or 'failed'."""
    started = time.perf_counter()
    raw_body = raw_message.get("Body", "")
    receipt_handle = raw_message.get("ReceiptHandle")
    sqs_message_id = raw_message.get("MessageId")

    try:
        payload_dict = json.loads(raw_body)
        event = OrderEventMessage.model_validate(payload_dict)
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        NOTIFICATION_MESSAGES_FAILED_TOTAL.labels(reason="invalid_payload").inc()
        NOTIFICATION_PROCESSING_DURATION_SECONDS.labels(outcome="failed").observe(
            time.perf_counter() - started
        )
        logger.error(
            "Invalid SQS order event payload; leaving for redrive/DLQ",
            extra={"sqs_message_id": sqs_message_id, "error": str(exc)},
        )
        return "failed"

    req_id = _extract_request_id(raw_message, event.request_id)
    token = request_id_ctx.set(req_id)
    try:
        try:
            is_new = await _record_event_idempotently(
                session_factory,
                event,
                raw_body,
                req_id,
            )
        except Exception as exc:
            NOTIFICATION_MESSAGES_FAILED_TOTAL.labels(reason="db_error").inc()
            NOTIFICATION_PROCESSING_DURATION_SECONDS.labels(outcome="failed").observe(
                time.perf_counter() - started
            )
            logger.error(
                "Database error while recording notification event; leaving for redrive/DLQ",
                extra={
                    "sqs_message_id": sqs_message_id,
                    "event_id": str(event.event_id),
                    "order_id": str(event.data.order_id),
                    "error": str(exc),
                },
            )
            return "failed"

        if is_new:
            logger.info(
                "Order notification sent",
                extra={
                    "event_id": str(event.event_id),
                    "event_type": event.event_type,
                    "order_id": str(event.data.order_id),
                    "user_id": str(event.data.user_id),
                    "order_status": event.data.status,
                    "total_amount_cents": event.data.total_amount_cents,
                    "currency": event.data.currency,
                    "failure_reason": event.data.failure_reason,
                },
            )
        else:
            logger.info(
                "Duplicate order event ignored",
                extra={
                    "event_id": str(event.event_id),
                    "event_type": event.event_type,
                    "order_id": str(event.data.order_id),
                },
            )

        # Delete message ONLY after DB commit succeeded
        if receipt_handle:
            try:
                await delete_message(settings.sqs_queue_url, receipt_handle)
            except (BotoCoreError, ClientError, OSError, TimeoutError) as exc:
                NOTIFICATION_MESSAGES_FAILED_TOTAL.labels(reason="sqs_delete_error").inc()
                NOTIFICATION_PROCESSING_DURATION_SECONDS.labels(outcome="failed").observe(
                    time.perf_counter() - started
                )
                logger.error(
                    "Failed to delete SQS message after DB commit",
                    extra={
                        "sqs_message_id": sqs_message_id,
                        "event_id": str(event.event_id),
                        "error": str(exc),
                    },
                )
                return "failed"

        outcome = "processed" if is_new else "duplicate"
        if is_new:
            NOTIFICATION_MESSAGES_PROCESSED_TOTAL.labels(event_type=event.event_type).inc()
        else:
            NOTIFICATION_MESSAGES_DUPLICATE_TOTAL.labels(event_type=event.event_type).inc()
        NOTIFICATION_PROCESSING_DURATION_SECONDS.labels(outcome=outcome).observe(
            time.perf_counter() - started
        )
        return outcome
    finally:
        request_id_ctx.reset(token)


async def poll_and_process_once(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    stop_event: asyncio.Event | None = None,
) -> dict[str, int]:
    """Poll SQS once and process returned messages, stopping cleanly between messages on shutdown."""
    counts = {"processed": 0, "duplicate": 0, "failed": 0}
    if stop_event is not None and stop_event.is_set():
        return counts

    messages = await receive_messages(
        settings.sqs_queue_url,
        settings.sqs_max_messages,
        settings.sqs_wait_time_seconds,
    )
    for msg in messages:
        outcome = await process_sqs_message(msg, session_factory, settings)
        counts[outcome] += 1
        if stop_event is not None and stop_event.is_set():
            break
    return counts


async def run_consumer_loop(
    stop_event: asyncio.Event,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Long-running SQS consumer loop that finishes the current message on stop_event."""
    logger.info("SQS notification consumer loop started", extra={"queue_url": settings.sqs_queue_url})
    while not stop_event.is_set():
        try:
            await poll_and_process_once(session_factory, settings, stop_event=stop_event)
        except Exception as exc:
            logger.error("SQS poll iteration failed", extra={"error": str(exc)})
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=2.0)
    logger.info("SQS notification consumer loop exited cleanly")
