# ShopSphere — System Architecture & Design

This document defines the service boundaries, API contracts, database schemas, SQS message format, and checkout saga sequences (including failure and recovery paths) for **ShopSphere**.

---

## 1. Architecture Overview

ShopSphere is an event-driven microservices e-commerce platform structured as a single monorepo with strictly independent services:

```text
Browser (frontend/ static HTML/CSS/JS)
   │
   ▼  (relative /api/* calls)
Nginx (frontend/nginx.conf.template)
   ├── /api/auth, /api/products, /api/cart ──▶ services/catalog (HTTP :8001) ──▶ Redis + PostgreSQL (schema: catalog)
   └── /api/orders                         ──▶ services/order   (HTTP :8002) ──▶ PostgreSQL (schema: orders)
                                                  ├── HTTP (internal) ──▶ services/catalog
                                                  ├── HTTP (internal) ──▶ services/inventory (HTTP :8003) ──▶ PostgreSQL (schema: inventory)
                                                  └── AWS SQS (boto3) ──▶ services/notification-worker     ──▶ PostgreSQL (schema: notifications)
```

### Key Architectural Rules

- **Independent services**: Each directory under `services/` has its own `requirements.txt` (all versions pinned), configuration module, Alembic migrations, test suite, `.env.example`, and `README.md`. Services do not import Python code from one another.
- **Database isolation**: Each service owns a dedicated PostgreSQL schema (`catalog`, `inventory`, `orders`, `notifications`). No service reads or writes another service's tables.
- **Separate migrations**: Database migrations (`alembic upgrade head`) are run as an explicit standalone command, never during application startup.
- **Internal-only inventory**: `services/inventory` is never exposed through Nginx; only `services/order` calls it over the internal network.
- **Observability & Operations**:
  - HTTP services (`catalog`, `inventory`, `order`) expose `GET /health/live`, `GET /health/ready`, and `GET /metrics` (Prometheus text format).
  - All services emit structured JSON logs to `stdout` and propagate `X-Request-ID` across HTTP calls and SQS messages.
  - All HTTP services and `notification-worker` handle `SIGTERM` gracefully (draining in-flight work, cancelling background tasks, and closing DB/Redis connections).
  - All configuration is read from environment variables with no hardcoded secrets or `localhost` URLs in application code.
  - `REDIS_URL` supports both `redis://` and `rediss://`.

---

## 2. Nginx Routing Contract (`frontend/nginx.conf.template`)

Uses the official Nginx image's `/etc/nginx/templates/default.conf.template` mechanism (`envsubst`).

| Path Prefix | Upstream | Notes |
|---|---|---|
| `/` | Static files (`/usr/share/nginx/html`) | Serves HTML/CSS/JS storefront (`try_files` fallback) |
| `/api/auth` | `${CATALOG_UPSTREAM}` | Authentication endpoints |
| `/api/products` | `${CATALOG_UPSTREAM}` | Product listing & detail |
| `/api/cart` | `${CATALOG_UPSTREAM}` | Redis-backed shopping cart |
| `/api/orders` | `${ORDER_UPSTREAM}` | Checkout & order history/status |
| `/internal/*` | *Not routed* | Never exposed by Nginx |

Nginx forwards `X-Request-ID` (using incoming `$http_x_request_id` or Nginx `$request_id`), `Host`, `X-Real-IP`, and `X-Forwarded-For`.

---

## 3. Cross-Cutting Contracts

### 3.1 Request ID & JSON Logging

- Incoming HTTP requests check for `X-Request-ID`. If absent, a UUIDv4 is generated.
- `X-Request-ID` is echoed on the HTTP response and attached to all structured JSON log lines emitted during that request.
- Outgoing service-to-service HTTP requests (`order` -> `catalog`, `order` -> `inventory`) forward `X-Request-ID`.
- SQS events carry `request_id` in both the JSON payload and `MessageAttributes`.

Standard JSON log record fields:
```json
{
  "timestamp": "2026-12-13T17:30:00.123456Z",
  "level": "INFO",
  "service": "order",
  "request_id": "8b7d2c1e-...",
  "logger": "app.saga",
  "message": "Order confirmed",
  "order_id": "3fa85f64-..."
}
```

### 3.2 Health & Prometheus Metrics

- **`GET /health/live`**: Liveness probe. Returns `200 OK` (`{"status": "ok"}`) while the process is running.
- **`GET /health/ready`**: Readiness probe. Verifies connectivity to required backing stores (`SELECT 1` on PostgreSQL; `PING` on Redis for `catalog`). Returns `200 OK` or `503 Service Unavailable`.
- **`GET /metrics`**: Prometheus exposition format (`text/plain; version=0.0.4`):
  - All HTTP services:
    - `http_requests_total{service, method, path, status_code}` (Counter)
    - `http_request_duration_seconds{service, method, path}` (Histogram)
    - `http_request_errors_total{service, method, path, status_code}` (Counter, 5xx responses)
  - `order` service additionally exposes:
    - `order_payment_failures_total` (Counter)
    - `order_checkout_duration_seconds{outcome}` (Histogram)
    - `order_created_total{status}` (Counter)

### 3.3 Service-to-Service HTTP Resilience

Calls from `order` to `catalog` and `inventory` use an async `httpx` client configured via environment variables:
- Request timeout: `HTTP_TIMEOUT_SECONDS` (e.g. `5.0`)
- Max retries: `HTTP_MAX_RETRIES` (e.g. `3`)
- Exponential backoff: `HTTP_BACKOFF_BASE_SECONDS * (2 ** attempt)` with small jitter
- **Retry policy**: Retry on network/connect errors, read/write timeouts, and HTTP `5xx` responses (`502`, `503`, `504`). Never retry `4xx` responses (`400`, `401`, `404`, `409`, `422`).

---

## 4. API Contracts

### 4.1 `services/catalog`

#### Authentication

- **`POST /api/auth/register`**
  - Request:
    ```json
    {
      "email": "alice@example.com",
      "password": "strongpassword123",
      "full_name": "Alice Smith"
    }
    ```
  - Responses:
    - `201 Created`:
      ```json
      {
        "user": {
          "id": "uuid",
          "email": "alice@example.com",
          "full_name": "Alice Smith",
          "created_at": "2026-12-13T17:30:00Z"
        },
        "access_token": "jwt...",
        "token_type": "bearer"
      }
      ```
    - `409 Conflict`: Email already registered.
    - `422 Unprocessable Entity`: Invalid email or password shorter than 8 characters.

- **`POST /api/auth/login`**
  - Request: `{ "email": "alice@example.com", "password": "strongpassword123" }`
  - Responses:
    - `200 OK`: `{ "access_token": "jwt...", "token_type": "bearer", "user": { ... } }`
    - `401 Unauthorized`: Invalid email or password.

- **`GET /api/auth/me`**
  - Headers: `Authorization: Bearer <jwt>`
  - Responses:
    - `200 OK`: `{ "id": "uuid", "email": "...", "full_name": "...", "created_at": "..." }`
    - `401 Unauthorized`: Missing, expired, or invalid JWT.

JWT claims: `sub` (user UUID string), `email`, `exp`, `iat`. Signed with `JWT_SECRET` and `JWT_ALGORITHM` (`HS256`).

#### Products (Redis-cached with invalidation)

- **`GET /api/products`**
  - Query params: `limit` (int, default `20`, max `100`), `offset` (int, default `0`), `category` (optional string), `search` (optional string).
  - Cache key: `catalog:products:v{version}:limit={limit}:offset={offset}:cat={category}:q={search}` with TTL `PRODUCT_CACHE_TTL_SECONDS`.
  - Response `200 OK`:
    ```json
    {
      "items": [
        {
          "id": "uuid",
          "sku": "SHOP-001",
          "name": "Wireless Mechanical Keyboard",
          "description": "Compact 75% tactile mechanical keyboard.",
          "price_cents": 12900,
          "currency": "USD",
          "category": "Electronics",
          "image_url": "/images/keyboard.png",
          "active": true,
          "created_at": "2026-12-13T17:00:00Z",
          "updated_at": "2026-12-13T17:00:00Z"
        }
      ],
      "total": 8,
      "limit": 20,
      "offset": 0
    }
    ```

- **`GET /api/products/{product_id}`**
  - Cache key: `catalog:product:{product_id}` with TTL `PRODUCT_CACHE_TTL_SECONDS`.
  - Responses: `200 OK` (product object) or `404 Not Found`.

- **`POST /api/products`** (Bearer JWT required)
  - Creates a product, increments `catalog:products:version` in Redis, returns `201 Created`.

- **`PUT /api/products/{product_id}`** (Bearer JWT required)
  - Updates a product, deletes `catalog:product:{product_id}`, and increments `catalog:products:version`, returns `200 OK`.

- **`DELETE /api/products/{product_id}`** (Bearer JWT required)
  - Soft-deletes (`active = false`) or deletes a product, invalidates `catalog:product:{product_id}`, increments `catalog:products:version`, returns `204 No Content`.

#### Cart (Redis with sliding TTL)

All cart endpoints require `Authorization: Bearer <jwt>`. Cart state is stored in Redis at `cart:{user_id}` as a hash/JSON map of `product_id -> quantity`, with TTL `CART_TTL_SECONDS` refreshed on every mutation.

- **`GET /api/cart`** -> `200 OK`:
  ```json
  {
    "user_id": "uuid",
    "items": [
      {
        "product_id": "uuid",
        "name": "Wireless Mechanical Keyboard",
        "price_cents": 12900,
        "currency": "USD",
        "quantity": 2,
        "line_total_cents": 25800
      }
    ],
    "total_cents": 25800,
    "ttl_seconds": 86400
  }
  ```
- **`POST /api/cart/items`**: `{ "product_id": "uuid", "quantity": 1 }` -> validates product exists & is active, adds/increments quantity, refreshes TTL, returns `200 OK` (updated cart).
- **`PUT /api/cart/items/{product_id}`**: `{ "quantity": 3 }` -> sets quantity (removes item if `quantity == 0`), refreshes TTL, returns `200 OK` (updated cart).
- **`DELETE /api/cart/items/{product_id}`**: removes item, refreshes TTL, returns `200 OK` (updated cart).
- **`DELETE /api/cart`**: clears cart key, returns `204 No Content`.

---

### 4.2 `services/inventory` (Internal API Only)

Optionally checks `X-Internal-Token` header if `INTERNAL_API_TOKEN` is configured.

- **`GET /internal/inventory/stock/{product_id}`**
  - Responses: `200 OK` `{ "product_id": "uuid", "available": 50, "reserved": 2, "updated_at": "..." }` or `404 Not Found`.

- **`PUT /internal/inventory/stock/{product_id}`**
  - Request: `{ "available": 50 }` (`available >= 0`)
  - Upserts `stock_items` row for `product_id`. Returns `200 OK`.

- **`POST /internal/inventory/reserve`**
  - Request:
    ```json
    {
      "order_id": "uuid",
      "items": [
        { "product_id": "uuid", "quantity": 2 }
      ]
    }
    ```
  - Behavior:
    - Idempotent by `order_id`:
      - If reservation exists with `status == "RESERVED"` and identical normalized items -> `200 OK` `{ "order_id": "uuid", "status": "RESERVED", "items": [...] }`.
      - If reservation exists with `status == "RESERVED"` and different items -> `409 Conflict`.
      - If reservation exists with `status == "RELEASED"` -> `409 Conflict` (tombstone prevents delayed out-of-order reserve).
    - Otherwise, locks requested `stock_items` rows in deterministic ascending `product_id` order (`SELECT ... FOR UPDATE`) to prevent deadlocks and overselling:
      - Missing `product_id` -> `404 Not Found`.
      - Any item with `available < quantity` -> rollback entire transaction and return `409 Conflict` `{ "detail": "Insufficient stock", "product_id": "uuid", "requested": 2, "available": 1 }`.
      - Otherwise atomically decrements `available`, increments `reserved`, inserts `reservations` (`RESERVED`) + `reservation_items`, commits, and returns `200 OK`.

- **`POST /internal/inventory/release`**
  - Request: `{ "order_id": "uuid" }`
  - Behavior:
    - Idempotent by `order_id`:
      - Locks `reservations` row for `order_id` (`FOR UPDATE`).
      - If `status == "RESERVED"`: returns each item's `quantity` back to `stock_items.available` and subtracts from `stock_items.reserved` (locking `stock_items` in sorted `product_id` order), sets `status = "RELEASED"`, commits, and returns `200 OK`.
      - If `status == "RELEASED"`: returns `200 OK` immediately (no-op).
      - If no reservation exists for `order_id`: inserts a `RELEASED` tombstone row (`reservations` with `status = "RELEASED"` and zero items) and returns `200 OK`. This guarantees idempotency and blocks any late in-flight `reserve` for the same `order_id`.

---

### 4.3 `services/order`

All `/api/orders*` endpoints require `Authorization: Bearer <jwt>`. The service verifies the JWT locally using `JWT_SECRET` and `JWT_ALGORITHM` without querying `catalog`'s database.

- **`POST /api/orders`**
  - Headers:
    - `Authorization: Bearer <jwt>`
    - `Idempotency-Key: <non-empty string, max 128 chars>` (required; missing returns `400 Bad Request`)
  - Request:
    ```json
    {
      "items": [
        { "product_id": "uuid", "quantity": 2 }
      ]
    }
    ```
  - Responses:
    - `201 Created` (new order) / `200 OK` (idempotent replay with matching `Idempotency-Key` and matching canonical payload hash):
      ```json
      {
        "id": "uuid",
        "user_id": "uuid",
        "idempotency_key": "req-123",
        "status": "CONFIRMED",
        "payment_status": "SUCCEEDED",
        "stock_status": "RESERVED",
        "event_status": "PUBLISHED",
        "total_amount_cents": 25800,
        "currency": "USD",
        "failure_reason": null,
        "items": [
          {
            "product_id": "uuid",
            "product_name": "Wireless Mechanical Keyboard",
            "unit_price_cents": 12900,
            "quantity": 2,
            "line_total_cents": 25800
          }
        ],
        "created_at": "2026-12-13T17:30:00Z",
        "updated_at": "2026-12-13T17:30:01Z"
      }
      ```
    - `400 Bad Request`: Missing/empty `Idempotency-Key`, empty items, or unknown/inactive product.
    - `409 Conflict`: `Idempotency-Key` reused by the same user with a different request payload.

- **`GET /api/orders`**
  - Query params: `limit` (default `20`, max `100`), `offset` (default `0`).
  - Response `200 OK`: `{ "items": [ ... ], "total": 5, "limit": 20, "offset": 0 }` (scoped to `current_user.id`, newest first).

- **`GET /api/orders/{order_id}`**
  - Response `200 OK` (order object if owned by `current_user.id`) or `404 Not Found`.

---

## 5. Database Schemas

All services share or connect to PostgreSQL using separate schemas (`version_table_schema` in Alembic matches each service's schema).

### 5.1 Schema `catalog` (`services/catalog`)

- **`catalog.users`**
  - `id` `UUID` PK
  - `email` `VARCHAR(320)` NOT NULL UNIQUE
  - `password_hash` `VARCHAR(255)` NOT NULL
  - `full_name` `VARCHAR(200)` NOT NULL
  - `created_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
- **`catalog.products`**
  - `id` `UUID` PK
  - `sku` `VARCHAR(64)` NOT NULL UNIQUE
  - `name` `VARCHAR(255)` NOT NULL
  - `description` `TEXT` NOT NULL DEFAULT `''`
  - `price_cents` `INTEGER` NOT NULL CHECK (`price_cents >= 0`)
  - `currency` `VARCHAR(3)` NOT NULL DEFAULT `'USD'`
  - `category` `VARCHAR(100)` NOT NULL DEFAULT `'General'`
  - `image_url` `VARCHAR(512)` NOT NULL DEFAULT `''`
  - `active` `BOOLEAN` NOT NULL DEFAULT `true`
  - `created_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `updated_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - Indexes: `ix_catalog_products_category`, `ix_catalog_products_active`

### 5.2 Schema `inventory` (`services/inventory`)

- **`inventory.stock_items`**
  - `product_id` `UUID` PK
  - `available` `INTEGER` NOT NULL CHECK (`available >= 0`)
  - `reserved` `INTEGER` NOT NULL DEFAULT `0` CHECK (`reserved >= 0`)
  - `updated_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
- **`inventory.reservations`**
  - `id` `UUID` PK
  - `order_id` `UUID` NOT NULL UNIQUE
  - `status` `VARCHAR(32)` NOT NULL (`RESERVED` | `RELEASED`)
  - `created_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `updated_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `released_at` `TIMESTAMPTZ` NULL
- **`inventory.reservation_items`**
  - `id` `UUID` PK
  - `reservation_id` `UUID` NOT NULL REFERENCES `inventory.reservations(id)` ON DELETE CASCADE
  - `product_id` `UUID` NOT NULL
  - `quantity` `INTEGER` NOT NULL CHECK (`quantity > 0`)
  - Unique constraint: `(reservation_id, product_id)`

### 5.3 Schema `orders` (`services/order`)

- **`orders.orders`**
  - `id` `UUID` PK
  - `user_id` `UUID` NOT NULL
  - `idempotency_key` `VARCHAR(128)` NOT NULL
  - `request_hash` `VARCHAR(64)` NOT NULL (SHA-256 of canonicalized items)
  - `status` `VARCHAR(32)` NOT NULL (`PENDING` | `CONFIRMED` | `FAILED`)
  - `payment_status` `VARCHAR(32)` NOT NULL (`PENDING` | `SUCCEEDED` | `FAILED`)
  - `stock_status` `VARCHAR(32)` NOT NULL (`NONE` | `RESERVED` | `RELEASE_PENDING` | `RELEASED`)
  - `event_id` `UUID` NOT NULL (stable event ID for SQS retries & worker deduplication)
  - `event_status` `VARCHAR(32)` NOT NULL (`NONE` | `PENDING` | `PUBLISHED`)
  - `total_amount_cents` `INTEGER` NOT NULL CHECK (`total_amount_cents >= 0`)
  - `currency` `VARCHAR(3)` NOT NULL DEFAULT `'USD'`
  - `failure_reason` `TEXT` NULL
  - `created_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `updated_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `published_at` `TIMESTAMPTZ` NULL
  - Unique constraint: `uq_orders_user_idempotency` on `(user_id, idempotency_key)`
  - Indexes for recovery queries: `ix_orders_status_updated_at`, `ix_orders_stock_status`, `ix_orders_event_status`
- **`orders.order_items`**
  - `id` `UUID` PK
  - `order_id` `UUID` NOT NULL REFERENCES `orders.orders(id)` ON DELETE CASCADE
  - `product_id` `UUID` NOT NULL
  - `product_name` `VARCHAR(255)` NOT NULL
  - `unit_price_cents` `INTEGER` NOT NULL CHECK (`unit_price_cents >= 0`)
  - `quantity` `INTEGER` NOT NULL CHECK (`quantity > 0`)
  - `line_total_cents` `INTEGER` NOT NULL CHECK (`line_total_cents >= 0`)

### 5.4 Schema `notifications` (`services/notification-worker`)

- **`notifications.processed_events`**
  - `id` `UUID` PK
  - `event_id` `UUID` NOT NULL UNIQUE
  - `order_id` `UUID` NOT NULL
  - `event_type` `VARCHAR(64)` NOT NULL
  - `user_id` `UUID` NOT NULL
  - `request_id` `VARCHAR(64)` NULL
  - `payload_json` `TEXT` NOT NULL
  - `processed_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`

---

## 6. SQS Message Format

Published by `services/order` to `SQS_QUEUE_URL` and consumed by `services/notification-worker`.

### Message Body (JSON)

```json
{
  "event_id": "a1b2c3d4-...",
  "event_type": "ORDER_CONFIRMED",
  "occurred_at": "2026-12-13T17:30:01.456789Z",
  "request_id": "8b7d2c1e-...",
  "data": {
    "order_id": "3fa85f64-...",
    "user_id": "7c9e6679-...",
    "status": "CONFIRMED",
    "total_amount_cents": 25800,
    "currency": "USD",
    "failure_reason": null,
    "items": [
      {
        "product_id": "uuid",
        "product_name": "Wireless Mechanical Keyboard",
        "unit_price_cents": 12900,
        "quantity": 2,
        "line_total_cents": 25800
      }
    ]
  }
}
```

- `event_type`: `"ORDER_CONFIRMED"` or `"ORDER_FAILED"`.
- `event_id`: Generated when the order is created (`orders.orders.event_id`) and reused across every SQS publish retry so downstream consumers see the exact same `event_id` on duplicate deliveries.
- `MessageAttributes`:
  - `event_type`: `StringValue` (`ORDER_CONFIRMED` | `ORDER_FAILED`)
  - `request_id`: `StringValue` (propagated `X-Request-ID`)

### Worker Delivery & DLQ Semantics

1. Worker long-polls `SQS_QUEUE_URL` (`WaitTimeSeconds = SQS_WAIT_TIME_SECONDS`).
2. For each message, worker parses JSON and validates `event_id`, `event_type`, and `data.order_id`.
3. Worker starts a DB transaction and checks/inserts `notifications.processed_events` (`UNIQUE (event_id)`):
   - **Duplicate**: If `event_id` already exists, worker logs a duplicate-ignored info message, commits, and calls `delete_message` (already processed).
   - **New event**: Worker logs the confirmation/failure notification to `stdout` in JSON, commits the DB row, and **only after DB commit succeeds** calls `sqs.delete_message`.
4. **Failure handling**: On malformed JSON or any DB/processing exception, worker rolls back the DB transaction, logs the error, and **does not delete** the SQS message. Once SQS visibility timeout expires, SQS redelivers the message until the configured SQS redrive policy moves it to the Dead Letter Queue (DLQ).

---

## 7. Checkout Sequence & Failure / Recovery Paths

### 7.1 Happy Path

```mermaid
sequenceDiagram
    actor User
    participant FE as Frontend / Nginx
    participant Order as Order Service
    participant Cat as Catalog Service
    participant Inv as Inventory Service
    participant SQS as AWS SQS
    participant Worker as Notification Worker

    User->>FE: Click Checkout (with Idempotency-Key)
    FE->>Order: POST /api/orders (JWT, Idempotency-Key, items)
    Order->>Cat: GET /api/products/{id} (X-Request-ID, retries)
    Cat-->>Order: Authoritative product price & name
    Order->>Order: Persist Order (status=PENDING, payment=PENDING, stock=NONE, event=NONE)
    Order->>Inv: POST /internal/inventory/reserve (order_id, items)
    Inv->>Inv: Lock stock_items ORDER BY product_id FOR UPDATE; reserve
    Inv-->>Order: 200 RESERVED
    Order->>Order: Simulate payment (PAYMENT_FAILURE_RATE) -> SUCCEEDED
    Order->>Order: Update Order (status=CONFIRMED, payment=SUCCEEDED, stock=RESERVED, event=PENDING)
    Order->>SQS: SendMessage(ORDER_CONFIRMED, event_id)
    SQS-->>Order: 200 MessageId
    Order->>Order: Update Order (event=PUBLISHED)
    Order-->>FE: 201 Created (CONFIRMED)
    FE->>Cat: DELETE /api/cart
    SQS->>Worker: ReceiveMessage(ORDER_CONFIRMED)
    Worker->>Worker: Insert notifications.processed_events + Log confirmation
    Worker->>SQS: DeleteMessage
```

### 7.2 Failure & Recovery Matrix

| Failure Scenario | Immediate Behavior | Durable State Left | Recovery Mechanism |
|---|---|---|---|
| **Duplicate `Idempotency-Key` (same payload)** | Lookup `(user_id, idempotency_key)` before saga starts | Existing order untouched | Returns existing order (`200 OK`); never creates a second order |
| **Duplicate `Idempotency-Key` (different payload)** | Hash mismatch detected | Existing order untouched | Returns `409 Conflict` |
| **Concurrent checkouts for last item** | `inventory` locks `stock_items` in sorted `product_id` order (`FOR UPDATE`) | Winner gets `RESERVED`; loser gets `409` | Loser marks order `FAILED` (`insufficient_stock`), `stock_status=NONE`, publishes `ORDER_FAILED` |
| **Inventory `reserve` times out / 5xx after retries** | Unknown if `inventory` committed reservation | `status=FAILED`, `payment_status=PENDING`, `stock_status=RELEASE_PENDING`, `event_status=PENDING` | Order background recovery calls `POST /internal/inventory/release` (which releases if reserved or writes `RELEASED` tombstone) |
| **Simulated payment fails** | `payment_status=FAILED`, `status=FAILED`, `stock_status=RELEASE_PENDING`, `event_status=PENDING`; calls `release(order_id)` | If release succeeds: `stock_status=RELEASED`; if release fails: stays `RELEASE_PENDING` | Recovery loop retries `release(order_id)` until `RELEASED` |
| **Stock release fails after payment failure** | Logged as error; order stays `FAILED` with `stock_status=RELEASE_PENDING` | `stock_status=RELEASE_PENDING` | Background recovery sweeps `stock_status=RELEASE_PENDING` with `FOR UPDATE SKIP LOCKED` and retries `inventory/release` |
| **Order process crashes mid-saga (`PENDING`)** | Order remains `status=PENDING` | `status=PENDING` with stale `updated_at` | Background recovery finds `PENDING` orders older than `ORDER_STUCK_TIMEOUT_SECONDS`, marks `FAILED` (`saga_timeout_recovered`), sets `stock_status=RELEASE_PENDING`, releases stock, and sets `event_status=PENDING` |
| **SQS publish fails on `CONFIRMED` (or `FAILED`) order** | Order commit already succeeded (`status=CONFIRMED`, `event_status=PENDING`); client still receives `201` `CONFIRMED` | `event_status=PENDING` | Background recovery sweeps `event_status=PENDING`, republishes to SQS with the same `event_id`, and sets `event_status=PUBLISHED` |
| **Worker crashes after DB commit, before `DeleteMessage`** | SQS visibility timeout expires and redelivers message | `event_id` exists in `notifications.processed_events` | Worker detects duplicate `event_id`, logs duplicate, and calls `DeleteMessage` |
| **Worker fails to process message (DB down / bad payload)** | Exception caught, DB rolled back, `DeleteMessage` NOT called | Nothing committed | SQS redelivers up to `maxReceiveCount` and moves to DLQ via redrive policy |
