# Inventory Service (`services/inventory`)

Internal-only microservice managing product stock levels and transactional stock reservations (`RESERVED`, `COMMITTED`, `RELEASED`) for ShopSphere.

## Features

- Dedicated PostgreSQL schema (`inventory`) with Alembic migrations (`alembic upgrade head`).
- Concurrency-safe row locking (`SELECT ... FOR UPDATE` in deterministic `product_id` order) to prevent overselling and deadlocks.
- Idempotent by `order_id` across `reserve`, `commit`, and `release` (with `RELEASED` tombstones to reject delayed out-of-order reservations).
- Structured JSON logging to `stdout` with `X-Request-ID` propagation.
- Health probes (`/health/live`, `/health/ready`) and Prometheus metrics (`/metrics`).

## Environment Variables

See `.env.example`. Required at runtime:

- `DATABASE_URL`: PostgreSQL async SQLAlchemy URL (e.g. `postgresql+asyncpg://user:pass@host:5432/db`).

Optional:

- `SERVICE_NAME` (default `inventory`)
- `HOST` (default `0.0.0.0`)
- `PORT` (default `8003`)
- `LOG_LEVEL` (default `INFO`)
- `DB_SCHEMA` (default `inventory`)
- `DB_POOL_SIZE` (default `10`)
- `DB_MAX_OVERFLOW` (default `10`)
- `INTERNAL_API_TOKEN` (if set, requires matching `X-Internal-Token` header on `/internal/inventory/*` endpoints)

## Setup & Commands

```bash
python -m venv .venv
# Activate venv, then install runtime dependencies:
pip install -r requirements.txt

# Or install runtime + test dependencies:
pip install -r requirements-dev.txt

# Run migrations (standalone, never on startup)
alembic upgrade head

# Seed initial stock for SHOP-001..SHOP-008
python -m app.seed

# Start service
uvicorn app.main:app --host 0.0.0.0 --port 8003

# Run unit & API tests (requires requirements-dev.txt)
pytest -v

# Run including real PostgreSQL concurrency tests (against a running PostgreSQL DB)
TEST_DATABASE_URL="postgresql+asyncpg://shopsphere:shopsphere@<host>:5432/shopsphere" pytest -v
```
