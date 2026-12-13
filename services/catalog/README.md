# Catalog Service (`services/catalog`)

Microservice managing user authentication (JWT), the product catalog (with Redis caching and PostgreSQL fallback), and the Redis-backed shopping cart for ShopSphere.

## Features

- Dedicated PostgreSQL schema (`catalog`) managed via Alembic (`alembic upgrade head`).
- JWT authentication (`POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`) with bcrypt password hashing and lowercased emails.
- Role-based product mutations: public product reads, admin-only `POST/PUT/DELETE /api/products`.
- Redis product caching with O(1) versioned list invalidation and automatic PostgreSQL fallback when Redis is unavailable.
- Atomic Redis Hash cart (`HINCRBY` + sliding TTL) supporting `redis://` and `rediss://`.
- Structured JSON logging to `stdout` with `X-Request-ID` propagation, `/health/live`, `/health/ready`, and `/metrics`.

## Environment Variables

See `.env.example`. Required at runtime:

- `DATABASE_URL`: PostgreSQL async SQLAlchemy URL.
- `REDIS_URL`: Redis URL (`redis://...` or `rediss://...`).
- `JWT_SECRET`: Non-empty secret key for signing/verifying JWTs (service refuses to start without it).

## Setup & Commands

```bash
python -m venv .venv
# Activate venv, then install runtime dependencies:
pip install -r requirements.txt

# Or install runtime + test dependencies:
pip install -r requirements-dev.txt

# Run migrations (standalone, never on startup)
alembic upgrade head

# Seed SHOP-001..SHOP-008 products (and optional SEED_ADMIN_EMAIL/SEED_ADMIN_PASSWORD)
python -m app.seed

# Start service
uvicorn app.main:app --host 0.0.0.0 --port 8001

# Run integration tests against PostgreSQL + Redis (requires requirements-dev.txt)
TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@<host>:5432/catalog_test" \
TEST_REDIS_URL="redis://<host>:6379/1" \
pytest -v
```
