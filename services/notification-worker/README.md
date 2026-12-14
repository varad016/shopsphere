# Notification Worker (`services/notification-worker`)

SQS consumer service that processes `ORDER_CONFIRMED` and `ORDER_FAILED` events from AWS SQS / ElasticMQ, deduplicates by `event_id` in PostgreSQL, logs structured JSON notifications, and exposes health and Prometheus metrics.

## Features

- Dedicated PostgreSQL schema (`notifications`) managed via Alembic (`alembic upgrade head`).
- Multi-replica-safe deduplication (`UNIQUE (event_id)` via `INSERT ... ON CONFLICT DO NOTHING`).
- Deletes an SQS message **only** after DB commit; leaves failures un-deleted for the SQS redrive policy / DLQ.
- Graceful `SIGTERM` shutdown: stops polling and finishes any in-flight message before exiting.
- Exposes `GET /health/live`, `GET /health/ready`, and `GET /metrics` (`notification_messages_processed_total`, `notification_messages_failed_total`, `notification_messages_duplicate_total`, `notification_processing_duration_seconds`).

## Environment Variables

See `.env.example`. Required at runtime:

- `DATABASE_URL`: PostgreSQL async SQLAlchemy URL.
- `SQS_QUEUE_URL`: Source SQS queue URL (`SQS_ENDPOINT_URL` optional for ElasticMQ).

## Setup & Commands

```bash
python -m venv .venv
# Activate venv, then install runtime dependencies:
pip install -r requirements.txt

# Or install runtime + test dependencies:
pip install -r requirements-dev.txt

# Run migrations (standalone, never on startup)
alembic upgrade head

# Start worker + health/metrics HTTP server
uvicorn app.main:app --host 0.0.0.0 --port 8004

# Run tests against PostgreSQL + ElasticMQ (requires requirements-dev.txt)
TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@<host>:5432/notification_test" \
TEST_SQS_ENDPOINT_URL="http://<host>:9324" \
pytest -v
```
