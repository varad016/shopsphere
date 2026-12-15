# ShopSphere — Operations Runbook

Operational reference for running, migrating, seeding, and monitoring every ShopSphere service.

---

## Service Summary

| Service | Directory | Port | DB Schema | Backing & Upstream Dependencies |
|---|---|---|---|---|
| **catalog** | `services/catalog` | `8001` | `catalog` | PostgreSQL, Redis (`redis://` or `rediss://`) |
| **order** | `services/order` | `8002` | `orders` | PostgreSQL, AWS SQS / ElasticMQ, `catalog`, `inventory` |
| **inventory** | `services/inventory` | `8003` | `inventory` | PostgreSQL (internal API only — never exposed via Nginx) |
| **notification-worker** | `services/notification-worker` | `8004` | `notifications` | PostgreSQL, AWS SQS / ElasticMQ |
| **frontend (Nginx)** | `frontend` | `80` | — | `catalog` (`${CATALOG_UPSTREAM}`), `order` (`${ORDER_UPSTREAM}`) |

---

## 1. `services/inventory`

- **Port**: `8003` (internal API only; do not route through Nginx)
- **Dependencies**: PostgreSQL (`inventory` schema)
- **Migration Command** (run separately before starting):
  ```bash
  alembic upgrade head
  ```
- **Seed Command** (deterministic UUIDv5 stock for `SHOP-001`..`SHOP-008`):
  ```bash
  python -m app.seed
  ```
- **Start Command**:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port 8003
  ```
- **Health & Metrics**: `GET /health/live`, `GET /health/ready`, `GET /metrics`
- **Environment Variables** (`services/inventory/.env.example`):

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Async PostgreSQL URL (`postgresql+asyncpg://...`) |
| `SERVICE_NAME` | No | `inventory` | Service name in logs & Prometheus labels |
| `HOST` | No | `0.0.0.0` | Bind host |
| `PORT` | No | `8003` | Listen port |
| `LOG_LEVEL` | No | `INFO` | Python log level |
| `DB_SCHEMA` | No | `inventory` | PostgreSQL schema owned by this service |
| `DB_POOL_SIZE` | No | `10` | SQLAlchemy connection pool size |
| `DB_MAX_OVERFLOW` | No | `10` | SQLAlchemy max overflow connections |
| `INTERNAL_API_TOKEN` | No | `""` | If non-empty, requires matching `X-Internal-Token` header |

---

## 2. `services/catalog`

- **Port**: `8001`
- **Dependencies**: PostgreSQL (`catalog` schema), Redis (`redis://` or `rediss://`)
- **Migration Command**:
  ```bash
  alembic upgrade head
  ```
- **Seed Command** (deterministic UUIDv5 products `SHOP-001`..`SHOP-008`, plus optional admin user):
  ```bash
  python -m app.seed
  ```
- **Start Command**:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port 8001
  ```
- **Health & Metrics**: `GET /health/live`, `GET /health/ready` (`503` only if PostgreSQL is down; reports Redis status in body), `GET /metrics`
- **Environment Variables** (`services/catalog/.env.example`):

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Async PostgreSQL URL (`postgresql+asyncpg://...`) |
| `REDIS_URL` | Yes | — | Redis URL (`redis://...` or `rediss://...`) |
| `JWT_SECRET` | Yes | — | Non-empty HMAC secret for signing/verifying JWTs |
| `SERVICE_NAME` | No | `catalog` | Service name in logs & metrics |
| `HOST` | No | `0.0.0.0` | Bind host |
| `PORT` | No | `8001` | Listen port |
| `LOG_LEVEL` | No | `INFO` | Python log level |
| `DB_SCHEMA` | No | `catalog` | PostgreSQL schema owned by this service |
| `DB_POOL_SIZE` | No | `10` | SQLAlchemy connection pool size |
| `DB_MAX_OVERFLOW` | No | `10` | SQLAlchemy max overflow connections |
| `JWT_ALGORITHM` | No | `HS256` | JWT signing algorithm |
| `JWT_EXPIRE_MINUTES` | No | `60` | JWT access token TTL in minutes |
| `PRODUCT_CACHE_TTL_SECONDS` | No | `300` | Redis product list/detail cache TTL |
| `CART_TTL_SECONDS` | No | `86400` | Sliding Redis cart TTL |
| `SEED_ADMIN_EMAIL` | No | `None` | Optional admin email created by `python -m app.seed` |
| `SEED_ADMIN_PASSWORD` | No | `None` | Optional admin password (required with `SEED_ADMIN_EMAIL`) |
| `SEED_ADMIN_NAME` | No | `ShopSphere Admin` | Display name for seeded admin user |

---

## 3. `services/order`

- **Port**: `8002`
- **Dependencies**: PostgreSQL (`orders` schema), `services/catalog`, `services/inventory`, AWS SQS (or ElasticMQ locally)
- **Migration Command**:
  ```bash
  alembic upgrade head
  ```
- **Start Command**:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port 8002
  ```
- **Health & Metrics**: `GET /health/live`, `GET /health/ready`, `GET /metrics` (includes `order_payment_failures_total`, `order_checkout_duration_seconds`, `order_created_total`)
- **Environment Variables** (`services/order/.env.example`):

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Async PostgreSQL URL (`postgresql+asyncpg://...`) |
| `JWT_SECRET` | Yes | — | Must match `catalog`'s `JWT_SECRET` |
| `CATALOG_BASE_URL` | Yes | — | HTTP(S) base URL of `services/catalog` |
| `INVENTORY_BASE_URL` | Yes | — | HTTP(S) base URL of `services/inventory` |
| `SQS_QUEUE_URL` | Yes | — | Target SQS queue URL |
| `SERVICE_NAME` | No | `order` | Service name in logs & metrics |
| `HOST` | No | `0.0.0.0` | Bind host |
| `PORT` | No | `8002` | Listen port |
| `LOG_LEVEL` | No | `INFO` | Python log level |
| `DB_SCHEMA` | No | `orders` | PostgreSQL schema owned by this service |
| `DB_POOL_SIZE` | No | `10` | SQLAlchemy connection pool size |
| `DB_MAX_OVERFLOW` | No | `10` | SQLAlchemy max overflow connections |
| `JWT_ALGORITHM` | No | `HS256` | JWT verification algorithm |
| `INTERNAL_API_TOKEN` | No | `None` | Forwarded as `X-Internal-Token` to `inventory` if set |
| `HTTP_TIMEOUT_SECONDS` | No | `3.0` | Per-attempt timeout for upstream calls |
| `HTTP_MAX_RETRIES` | No | `2` | Retries on network/timeout/5xx errors |
| `HTTP_BACKOFF_BASE_SECONDS` | No | `0.25` | Exponential backoff base delay |
| `CATALOG_FETCH_DEADLINE_SECONDS` | No | `10.0` | Overall deadline for concurrent catalog product lookups |
| `PAYMENT_FAILURE_RATE` | No | `0.0` | Simulated payment failure probability (`0.0` to `1.0`) |
| `PAYMENT_TIMEOUT_SECONDS` | No | `0.0` | Optional simulated payment delay in seconds |
| `ORDER_STUCK_TIMEOUT_SECONDS` | No | `120.0` | Age threshold before `PENDING` orders are recovered (must exceed worst-case saga duration) |
| `RECOVERY_INTERVAL_SECONDS` | No | `15.0` | Interval between background recovery sweeps |
| `RECOVERY_BATCH_SIZE` | No | `25` | Max rows claimed per recovery pass |
| `RECOVERY_ENABLED` | No | `true` | Enable background recovery loop |
| `SQS_ENDPOINT_URL` | No | `None` | Optional SQS endpoint URL (for ElasticMQ locally) |
| `AWS_REGION` | No | `None` | Optional AWS region override (otherwise uses default boto3 chain) |

*(AWS credentials come from the standard boto3 credential chain: IAM role / IRSA / environment variables / profile.)*

---

## 4. `services/notification-worker`

- **Port**: `8004` (health & Prometheus metrics HTTP server alongside the SQS consumer loop)
- **Dependencies**: PostgreSQL (`notifications` schema), AWS SQS (or ElasticMQ locally, with DLQ redrive policy configured on the source queue)
- **Migration Command**:
  ```bash
  alembic upgrade head
  ```
- **Start Command**:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port 8004
  ```
- **Health & Metrics**: `GET /health/live`, `GET /health/ready`, `GET /metrics` (`notification_messages_processed_total`, `notification_messages_failed_total`, `notification_messages_duplicate_total`, `notification_processing_duration_seconds`)
- **Environment Variables** (`services/notification-worker/.env.example`):

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Async PostgreSQL URL (`postgresql+asyncpg://...`) |
| `SQS_QUEUE_URL` | Yes | — | Source SQS queue URL |
| `SERVICE_NAME` | No | `notification-worker` | Service name in logs & metrics |
| `HOST` | No | `0.0.0.0` | Bind host |
| `PORT` | No | `8004` | Listen port |
| `LOG_LEVEL` | No | `INFO` | Python log level |
| `DB_SCHEMA` | No | `notifications` | PostgreSQL schema owned by this service |
| `DB_POOL_SIZE` | No | `5` | SQLAlchemy connection pool size |
| `DB_MAX_OVERFLOW` | No | `5` | SQLAlchemy max overflow connections |
| `SQS_ENDPOINT_URL` | No | `None` | Optional SQS endpoint URL (for ElasticMQ locally) |
| `AWS_REGION` | No | `None` | Optional AWS region override (otherwise uses default boto3 chain) |
| `SQS_WAIT_TIME_SECONDS` | No | `10` | SQS long-poll `WaitTimeSeconds` (`0`–`20`) |
| `SQS_MAX_MESSAGES` | No | `10` | Max messages per `ReceiveMessage` call (`1`–`10`) |
| `CONSUMER_ENABLED` | No | `true` | Enable background SQS consumer loop |
| `SHUTDOWN_GRACE_SECONDS` | No | `15.0` | Graceful drain window on `SIGTERM` to finish the current message |

---

## 5. `frontend/` (Nginx)

- **Port**: `80`
- **Dependencies**: `services/catalog`, `services/order`
- **Static Root**: `/usr/share/nginx/html` (contents of `frontend/`)
- **Nginx Template**: Mount `frontend/nginx.conf.template` to `/etc/nginx/templates/default.conf.template`
- **Start Command** (official Nginx container entrypoint):
  ```bash
  nginx -g "daemon off;"
  ```
- **Health Endpoint**: `GET /healthz` (`200 ok`)
- **Environment Variables**:

| Variable | Required | Example | Description |
|---|---|---|---|
| `CATALOG_UPSTREAM` | Yes | `catalog:8001` | `host:port` upstream for `/api/auth`, `/api/products`, `/api/cart` |
| `ORDER_UPSTREAM` | Yes | `order:8002` | `host:port` upstream for `/api/orders` |

---

## Startup & Migration Order

1. Start PostgreSQL, Redis, and SQS (with DLQ + `RedrivePolicy` attached to the orders queue).
2. Run `alembic upgrade head` in each backend service (`inventory`, `catalog`, `order`, `notification-worker`).
3. Run `python -m app.seed` in `inventory` and `catalog` (can run in either order; product UUIDs are deterministic via UUIDv5).
4. Start `inventory` (`8003`), `catalog` (`8001`), `order` (`8002`), `notification-worker` (`8004`), and `frontend` Nginx (`80`).
