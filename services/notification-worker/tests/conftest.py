import json
import os
from collections.abc import AsyncIterator

import boto3
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

TEST_DB = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:test@127.0.0.1:5432/notification_test",
)
TEST_SQS_ENDPOINT = os.getenv("TEST_SQS_ENDPOINT_URL", "http://127.0.0.1:9324")
TEST_MAIN_QUEUE_NAME = "notif-test-queue"
TEST_DLQ_NAME = "notif-test-dlq"

os.environ["DATABASE_URL"] = TEST_DB
os.environ["DB_SCHEMA"] = "notifications"
os.environ["SQS_ENDPOINT_URL"] = TEST_SQS_ENDPOINT
os.environ["AWS_ACCESS_KEY_ID"] = "test"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test"
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
os.environ["CONSUMER_ENABLED"] = "false"


def _ensure_test_queues() -> tuple[str, str]:
    client = boto3.client(
        "sqs",
        endpoint_url=TEST_SQS_ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    dlq_url = client.create_queue(QueueName=TEST_DLQ_NAME)["QueueUrl"]
    dlq_arn = client.get_queue_attributes(
        QueueUrl=dlq_url,
        AttributeNames=["QueueArn"],
    )["Attributes"]["QueueArn"]

    main_url = client.create_queue(
        QueueName=TEST_MAIN_QUEUE_NAME,
        Attributes={
            "VisibilityTimeout": "1",
            "RedrivePolicy": json.dumps(
                {
                    "deadLetterTargetArn": dlq_arn,
                    "maxReceiveCount": "2",
                }
            ),
        },
    )["QueueUrl"]
    return main_url, dlq_url


MAIN_QUEUE_URL, DLQ_URL = _ensure_test_queues()
os.environ["SQS_QUEUE_URL"] = MAIN_QUEUE_URL


@pytest.fixture(scope="session", autouse=True)
def apply_notifications_migrations() -> None:
    """Run Alembic migrations once against PostgreSQL notification_test."""
    from app.config import get_settings

    get_settings.cache_clear()
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")


@pytest.fixture
def sqs_test_client():
    """Return a boto3 SQS client connected to ElasticMQ."""
    return boto3.client(
        "sqs",
        endpoint_url=TEST_SQS_ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )


def drain_queue(sqs_client, queue_url: str) -> list[dict]:
    """Read and delete all visible messages from the given SQS queue."""
    collected: list[dict] = []
    while True:
        resp = sqs_client.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=0,
            MessageAttributeNames=["All"],
        )
        messages = resp.get("Messages", [])
        if not messages:
            break
        for msg in messages:
            collected.append(msg)
            sqs_client.delete_message(
                QueueUrl=queue_url,
                ReceiptHandle=msg["ReceiptHandle"],
            )
    return collected


@pytest.fixture
async def clean_state(sqs_test_client) -> AsyncIterator[None]:
    """Reset PostgreSQL notifications table and drain ElasticMQ queues before each test."""
    from app.config import get_settings
    from app.db import dispose_engine, get_engine

    get_settings.cache_clear()
    await dispose_engine()

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE TABLE notifications.processed_events CASCADE"))

    drain_queue(sqs_test_client, MAIN_QUEUE_URL)
    drain_queue(sqs_test_client, DLQ_URL)

    yield

    await dispose_engine()
    get_settings.cache_clear()
