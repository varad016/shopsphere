import asyncio
import json
import logging
from datetime import datetime, timezone
from functools import lru_cache

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

from app.config import get_settings
from app.logging_config import request_id_ctx
from app.models import Order, OrderStatus

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_sqs_client():
    """Create and cache boto3 SQS client using default AWS credential chain."""
    settings = get_settings()
    kwargs: dict = {
        "config": BotoConfig(
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 2, "mode": "standard"},
        )
    }
    if settings.sqs_endpoint_url:
        kwargs["endpoint_url"] = settings.sqs_endpoint_url
    if settings.aws_region:
        kwargs["region_name"] = settings.aws_region
    return boto3.client("sqs", **kwargs)


def build_order_event_payload(order: Order, request_id: str) -> dict:
    """Construct the canonical SQS event payload for an order outcome."""
    event_type = (
        "ORDER_CONFIRMED" if order.status == OrderStatus.CONFIRMED else "ORDER_FAILED"
    )
    return {
        "event_id": str(order.event_id),
        "event_type": event_type,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id,
        "data": {
            "order_id": str(order.id),
            "user_id": str(order.user_id),
            "status": order.status,
            "total_amount_cents": order.total_amount_cents,
            "currency": order.currency,
            "failure_reason": order.failure_reason,
            "items": [
                {
                    "product_id": str(item.product_id),
                    "product_name": item.product_name,
                    "unit_price_cents": item.unit_price_cents,
                    "quantity": item.quantity,
                    "line_total_cents": item.line_total_cents,
                }
                for item in order.items
            ],
        },
    }


def _send_message_sync(queue_url: str, body: str, event_type: str, request_id: str) -> str:
    client = get_sqs_client()
    resp = client.send_message(
        QueueUrl=queue_url,
        MessageBody=body,
        MessageAttributes={
            "event_type": {"DataType": "String", "StringValue": event_type},
            "request_id": {"DataType": "String", "StringValue": request_id},
        },
    )
    return str(resp["MessageId"])


class SqsPublisher:
    """Async wrapper running boto3 SQS publish calls off the asyncio event loop."""

    async def publish_order_event(
        self,
        order: Order,
        request_id: str | None = None,
    ) -> bool:
        """Publish ORDER_CONFIRMED or ORDER_FAILED to SQS off the event loop."""
        settings = get_settings()
        req_id = request_id or request_id_ctx.get()
        payload = build_order_event_payload(order, request_id=req_id)
        body = json.dumps(payload)
        event_type = payload["event_type"]
        try:
            message_id = await asyncio.to_thread(
                _send_message_sync,
                settings.sqs_queue_url,
                body,
                event_type,
                req_id,
            )
            logger.info(
                "Published order event to SQS",
                extra={
                    "order_id": str(order.id),
                    "event_id": str(order.event_id),
                    "event_type": event_type,
                    "message_id": message_id,
                },
            )
            return True
        except (BotoCoreError, ClientError, OSError, TimeoutError) as exc:
            logger.error(
                "Failed to publish order event to SQS",
                extra={
                    "order_id": str(order.id),
                    "event_id": str(order.event_id),
                    "event_type": event_type,
                    "error": str(exc),
                },
            )
            return False
