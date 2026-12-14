# Order Service (`services/order`)

Microservice handling checkout saga orchestration (`PENDING -> reserve -> pay -> CONFIRMED/FAILED`), order history/status, simulated payment, SQS event publishing, and multi-replica-safe background recovery for ShopSphere.

## Features

- Dedicated PostgreSQL schema (`orders`) managed via Alembic (`alembic upgrade head`).
- `Idempotency-Key` enforcement per user (`UNIQUE (user_id, idempotency_key)` with concurrent `IntegrityError` handling).
- Maximum 20 distinct items per order; concurrent `catalog` product lookups bounded by `CATALOG_FETCH_DEADLINE_SECONDS`.
- Conditional order state transitions (`UPDATE ... WHERE status = 'PENDING'`) preventing live checkout vs. stuck-order recovery races.
- Multi-replica-safe background recovery (`FOR UPDATE SKIP LOCKED`) for stuck `PENDING` orders, `COMMIT_PENDING` inventory commits, `RELEASE_PENDING` inventory releases, and `PENDING` SQS event outbox publishing.
- Prometheus metrics on `/metrics` including `order_payment_failures_total`, `order_checkout_duration_seconds`, and `order_created_total`.

## Environment Variables

See `.env.example`. Required at runtime:

- `DATABASE_URL`: PostgreSQL async SQLAlchemy URL.
- `JWT_SECRET`: Non-empty secret matching `catalog` for local JWT verification.
- `CATALOG_BASE_URL`: Base URL of `services/catalog`.
- `INVENTORY_BASE_URL`: Base URL of `services/inventory`.
- `SQS_QUEUE_URL`: Target SQS queue URL (`SQS_ENDPOINT_URL` optional for ElasticMQ).

## Setup & Commands

```bash
python -m venv .venv
# Activate venv, then install runtime dependencies:
pip install -r requirements.txt

# Or install runtime + test dependencies:
pip install -r requirements-dev.txt

# Run migrations (standalone, never on startup)
alembic upgrade head

# Start service
uvicorn app.main:app --host 0.0.0.0 --port 8002

# Run tests against PostgreSQL + ElasticMQ (requires requirements-dev.txt)
# Note: test_e2e_catalog_inventory_order.py requires the catalog and inventory
# test databases (TEST_CATALOG_DATABASE_URL, TEST_INVENTORY_DATABASE_URL) to exist
# and have their schemas migrated (`alembic upgrade head` is run by the test).
TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@<host>:5432/order_test" \
TEST_SQS_ENDPOINT_URL="http://<host>:9324" \
pytest -v
```
