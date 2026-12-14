import asyncio
from functools import lru_cache

import boto3
from botocore.config import Config as BotoConfig

from app.config import get_settings


@lru_cache(maxsize=1)
def get_sqs_client():
    """Create and cache boto3 SQS client using default AWS credential chain."""
    settings = get_settings()
    kwargs: dict = {
        "config": BotoConfig(
            connect_timeout=3,
            read_timeout=max(5, settings.sqs_wait_time_seconds + 5),
            retries={"max_attempts": 2, "mode": "standard"},
        )
    }
    if settings.sqs_endpoint_url:
        kwargs["endpoint_url"] = settings.sqs_endpoint_url
    if settings.aws_region:
        kwargs["region_name"] = settings.aws_region
    return boto3.client("sqs", **kwargs)


def _receive_sync(queue_url: str, max_messages: int, wait_time_seconds: int) -> list[dict]:
    client = get_sqs_client()
    resp = client.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=max_messages,
        WaitTimeSeconds=wait_time_seconds,
        MessageAttributeNames=["All"],
    )
    return list(resp.get("Messages", []))


def _delete_sync(queue_url: str, receipt_handle: str) -> None:
    client = get_sqs_client()
    client.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)


async def receive_messages(
    queue_url: str,
    max_messages: int,
    wait_time_seconds: int,
) -> list[dict]:
    """Long-poll SQS messages off the asyncio event loop."""
    return await asyncio.to_thread(
        _receive_sync,
        queue_url,
        max_messages,
        wait_time_seconds,
    )


async def delete_message(queue_url: str, receipt_handle: str) -> None:
    """Delete a processed SQS message off the asyncio event loop."""
    await asyncio.to_thread(_delete_sync, queue_url, receipt_handle)
