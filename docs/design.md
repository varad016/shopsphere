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
                                                  └── AWS SQS (boto3) ──▶ services/notification-worker (HTTP :8004) ──▶ PostgreSQL (schema: notifications)
```

### Key Architectural Rules

- **Independent services**: Each directory under `services/` has its own `requirements.txt` (all versions pinned), configuration module, Alembic migrations, test suite, `.env.example`, and `README.md`. Services do not import Python code from one another.
- **Database isolation**: Each service owns a dedicated PostgreSQL schema (`catalog`, `inventory`, `orders`, `notifications`). No service reads or writes another service's tables.
- **Separate migrations**: Database migrations (`alembic upgrade head`) are run as an explicit standalone command, never during application startup.
- **Internal-only inventory**: `services/inventory` is never exposed through Nginx; only `services/order` (and internal operators for stock seeding/updates) calls it over the internal network.
- **Observability & Operations**:
  - Every service (`catalog`, `inventory`, `order`, `notification-worker`) exposes `GET /health/live`, `GET /health/ready`, and `GET /metrics` (Prometheus text format).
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

- **`GET /health/live`**: Liveness probe. Returns `200 OK` (`{"status": "ok"}`) while the process (and for `notification-worker`, the consumer loop task) is alive; returns `503` if the consumer loop has crashed unexpectedly.
- **`GET /health/ready`**: Readiness probe. Verifies PostgreSQL connectivity (`SELECT 1`). Returns `503 Service Unavailable` if PostgreSQL is down. For `catalog`, also checks Redis (`PING`) and reports Redis status in the response body (`{"status": "ready" | "degraded", "postgres": true, "redis": true | false}` with `200 OK` when PostgreSQL is up, since product reads fall back to PostgreSQL).
- **`GET /metrics`**: Prometheus exposition format (`text/plain; version=0.0.4`):
  - HTTP services (`catalog`, `inventory`, `order`):
    - `http_requests_total{service, method, path, status_code}` (Counter)
    - `http_request_duration_seconds{service, method, path}` (Histogram)
    - `http_request_errors_total{service, method, path, status_code}` (Counter, 5xx responses)
  - `order` service additionally exposes:
    - `order_payment_failures_total` (Counter)
    - `order_checkout_duration_seconds{outcome}` (Histogram)
    - `order_created_total{status}` (Counter)
  - `notification-worker` exposes:
    - `notification_messages_processed_total{event_type}` (Counter)
    - `notification_messages_failed_total{reason}` (Counter)
    - `notification_messages_duplicate_total{event_type}` (Counter)
    - `notification_processing_duration_seconds{outcome}` (Histogram)

### 3.3 Service-to-Service HTTP Resilience & Saga Timeout Budget

Calls from `order` to `catalog` and `inventory` use an async `httpx` client configured via environment variables:
- Per-attempt request timeout: `HTTP_TIMEOUT_SECONDS` (default `3.0`)
- Max retries: `HTTP_MAX_RETRIES` (default `2`, i.e. up to `3` total attempts)
- Exponential backoff: `HTTP_BACKOFF_BASE_SECONDS * (2 ** attempt)` with jitter (default base `0.25s`)
- **Retry policy**: Retry on network/connect errors, read/write timeouts, and HTTP `5xx` responses (`502`, `503`, `504`). Never retry `4xx` responses (`400`, `401`, `403`, `404`, `409`, `422`).

**Worst-case saga time vs. `ORDER_STUCK_TIMEOUT_SECONDS`**:
- Orders are limited to at most `20` distinct items (`MAX_ORDER_ITEMS = 20`; duplicate `product_id`s are merged before counting, and > 20 distinct items returns `422 Unprocessable Entity`).
- Let `per_call_budget = (HTTP_MAX_RETRIES + 1) * HTTP_TIMEOUT_SECONDS + sum(backoff_delays)` (with defaults `HTTP_TIMEOUT_SECONDS=3.0`, `HTTP_MAX_RETRIES=2`, `HTTP_BACKOFF_BASE_SECONDS=0.25`, `per_call_budget ≈ 10s`).
- During checkout, `order` fetches the distinct products from `catalog` **concurrently** (`asyncio.gather` / `TaskGroup`) bounded by an overall deadline `CATALOG_FETCH_DEADLINE_SECONDS` (default `10.0s`), before calling `inventory/reserve` (`1` call with `per_call_budget`).
- `worst_case_saga_seconds = CATALOG_FETCH_DEADLINE_SECONDS + per_call_budget + PAYMENT_TIMEOUT_SECONDS + 10` (with defaults `10 + 10 + 0 + 10 = 30s`).
- `ORDER_STUCK_TIMEOUT_SECONDS` defaults to `120` seconds and **must** strictly exceed `worst_case_saga_seconds`; `order` validates this invariant at startup and refuses invalid configuration where `ORDER_STUCK_TIMEOUT_SECONDS <= worst_case_saga_seconds`.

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
  - Always assigns `role = "customer"` (any client-supplied `role` field is ignored). Admin users are created only via seed data / admin bootstrap command.
  - Responses:
    - `201 Created`:
      ```json
      {
        "user": {
          "id": "uuid",
          "email": "alice@example.com",
          "full_name": "Alice Smith",
          "role": "customer",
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
    - `200 OK`: `{ "id": "uuid", "email": "...", "full_name": "...", "role": "customer", "created_at": "..." }`
    - `401 Unauthorized`: Missing, expired, or invalid JWT.

JWT claims: `sub` (user UUID string), `email`, `role` (`"customer"` | `"admin"`), `exp`, `iat`. Signed with `JWT_SECRET` and `JWT_ALGORITHM` (`HS256`).

#### Products (Redis-cached with invalidation)

- **`GET /api/products`**
  - Public endpoint.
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
  - Public endpoint.
  - Cache key: `catalog:product:v{version}:{product_id}` with TTL `PRODUCT_CACHE_TTL_SECONDS` (`version` read once before DB query).
  - Responses: `200 OK` (product object) or `404 Not Found`.

- **`POST /api/products`** (**Admin only**: Bearer JWT with `role == "admin"`)
  - Non-admin returns `403 Forbidden`; missing/invalid JWT returns `401 Unauthorized`.
  - Creates a product, increments `catalog:products:version` in Redis, returns `201 Created`.

- **`PUT /api/products/{product_id}`** (**Admin only**: Bearer JWT with `role == "admin"`)
  - Non-admin returns `403 Forbidden`; missing/invalid JWT returns `401 Unauthorized`.
  - Updates a product, deletes `catalog:product:{product_id}`, and increments `catalog:products:version`, returns `200 OK`.

- **`DELETE /api/products/{product_id}`** (**Admin only**: Bearer JWT with `role == "admin"`)
  - Non-admin returns `403 Forbidden`; missing/invalid JWT returns `401 Unauthorized`.
  - Soft-deletes (`active = false`) a product, deletes `catalog:product:{product_id}`, increments `catalog:products:version`, returns `204 No Content`.

#### Cart (Redis with sliding TTL)

All cart endpoints require `Authorization: Bearer <jwt>`. Cart state is stored in Redis at `cart:{user_id}` as a hash of `product_id -> quantity`, with TTL `CART_TTL_SECONDS` refreshed on every mutation.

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

#### Seed Data & Matching Inventory Stock

Both `services/catalog` and `services/inventory` ship with idempotent seed commands (`python -m app.seed`). To ensure seeded catalog products and inventory stock share the exact same `product_id` UUIDs without cross-database reads or runtime coupling between `catalog` and `inventory`:
- Both seed modules use **only** `uuid.uuid5` with the exact same namespace constant (`SHOPSPHERE_PRODUCT_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")`) and the same canonical seed SKU list (`SHOP-001` through `SHOP-008`), deriving `product_id = uuid5(SHOPSPHERE_PRODUCT_NAMESPACE, sku)` deterministically. Both `services/catalog` and `services/inventory` include a unit test asserting the exact UUIDv5 produced for `SHOP-001`.
- `services/catalog/app/seed.py` upserts those 8 products (plus a seeded customer and seeded admin user configured via `SEED_ADMIN_EMAIL` / `SEED_ADMIN_PASSWORD` or skipped if unset).
- `services/inventory/app/seed.py` upserts initial `available` quantities into `inventory.stock_items` for those exact deterministic `product_id`s.
- Because the IDs are deterministic from SKU, `catalog` and `inventory` seed scripts can run independently in any order. For products created later by an admin via `POST /api/products`, an internal operator/setup call seeds stock via `PUT /internal/inventory/stock/{product_id}`.

---

### 4.2 `services/inventory` (Internal API Only)

Optionally enforces `X-Internal-Token` header if `INTERNAL_API_TOKEN` is set.

- **`GET /internal/inventory/stock/{product_id}`**
  - Responses: `200 OK` `{ "product_id": "uuid", "available": 50, "reserved": 2, "updated_at": "..." }` or `404 Not Found`.

- **`PUT /internal/inventory/stock/{product_id}`**
  - Request: `{ "available": 50 }` (`available >= 0`)
  - Upserts `stock_items` row for `product_id` (preserves existing `reserved`). Returns `200 OK`.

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
    1. Queries `SELECT ... FROM inventory.reservations WHERE order_id = :order_id FOR UPDATE`.
    2. If found:
       - `RESERVED` with identical normalized `{product_id, quantity}` set -> `200 OK` `{ "order_id": "uuid", "status": "RESERVED", "items": [...] }` (idempotent).
       - `RESERVED` with different items -> `409 Conflict`.
       - `COMMITTED` with identical normalized `{product_id, quantity}` set -> `200 OK` `{ "order_id": "uuid", "status": "COMMITTED", "items": [...] }` (idempotent).
       - `COMMITTED` with different items -> `409 Conflict`.
       - `RELEASED` -> `409 Conflict` (tombstone blocks delayed out-of-order reserve).
    3. If not found:
       - Locks requested `stock_items` rows in deterministic ascending `product_id` order (`SELECT ... FROM inventory.stock_items WHERE product_id IN (...) ORDER BY product_id FOR UPDATE`) to prevent deadlocks and overselling.
       - Missing `product_id` -> `404 Not Found`.
       - Any item with `available < quantity` -> rolls back transaction and returns `409 Conflict` `{ "detail": "Insufficient stock", "product_id": "uuid", "requested": 2, "available": 1 }`.
       - Atomically decrements `available -= quantity`, increments `reserved += quantity`, inserts `reservations` (`status = "RESERVED"`) and `reservation_items`, and commits.
    4. **Concurrent `reserve` unique-constraint conflict handling**: If two concurrent `reserve` requests for the same `order_id` both find no existing row in step 1 and race to insert `reservations(order_id)`, PostgreSQL raises `IntegrityError` (unique violation on `order_id`) for the losing transaction. The loser rolls back its transaction (undoing its uncommitted `stock_items` changes), re-reads `reservations` for `order_id` with `FOR UPDATE`, and applies step 2 (`200 OK` if `RESERVED` with matching items, `409 Conflict` otherwise).

- **`POST /internal/inventory/commit`**
  - Request: `{ "order_id": "uuid" }`
  - Behavior:
    1. Queries `SELECT ... FROM inventory.reservations WHERE order_id = :order_id FOR UPDATE`.
    2. If not found -> `404 Not Found`.
    3. If `status == "COMMITTED"` -> `200 OK` `{ "order_id": "uuid", "status": "COMMITTED" }` (idempotent).
    4. If `status == "RELEASED"` -> `409 Conflict` (cannot commit a released reservation).
    5. If `status == "RESERVED"`: locks referenced `stock_items` in ascending `product_id` order (`FOR UPDATE`), decrements `stock_items.reserved -= item.quantity` (leaving `available` unchanged), sets `reservations.status = "COMMITTED"`, `committed_at = now()`, commits, and returns `200 OK` `{ "order_id": "uuid", "status": "COMMITTED" }`.

- **`POST /internal/inventory/release`**
  - Request: `{ "order_id": "uuid" }`
  - Behavior:
    1. Queries `SELECT ... FROM inventory.reservations WHERE order_id = :order_id FOR UPDATE`.
    2. If found:
       - `RESERVED`: locks referenced `stock_items` in ascending `product_id` order (`FOR UPDATE`), adds `item.quantity` back to `available` and subtracts from `reserved`, sets `status = "RELEASED"`, `released_at = now()`, commits, and returns `200 OK` `{ "order_id": "uuid", "status": "RELEASED" }`.
       - `RELEASED`: returns `200 OK` `{ "order_id": "uuid", "status": "RELEASED" }` immediately (idempotent).
       - `COMMITTED`: returns `409 Conflict` (cannot release an already-committed reservation).
    3. If not found: inserts a `RELEASED` tombstone row (`reservations` with `status = "RELEASED"`, `released_at = now()`, and zero items) and commits, returning `200 OK` `{ "order_id": "uuid", "status": "RELEASED" }`. This guarantees idempotency and blocks any late in-flight `reserve` for the same `order_id`.
    4. **Concurrent `release` unique-constraint conflict handling**: If a concurrent `reserve` or `release` inserts `order_id` between step 1 and step 3, PostgreSQL raises `IntegrityError` on `order_id`. The handler rolls back, re-queries `SELECT ... FROM inventory.reservations WHERE order_id = :order_id FOR UPDATE`, and applies step 2 (e.g. if the concurrent `reserve` won the insert first, `release` now sees `RESERVED`, releases the stock, and transitions it to `RELEASED` returning `200 OK`; if another `release` won, returns `200 OK`; if `COMMITTED`, returns `409 Conflict`).

---

### 4.3 `services/order`

All `/api/orders*` endpoints require `Authorization: Bearer <jwt>`. The service verifies the JWT locally using `JWT_SECRET` and `JWT_ALGORITHM` without querying `catalog`'s database.

- **`POST /api/orders`**
  - Headers:
    - `Authorization: Bearer <jwt>`
    - `Idempotency-Key: <non-empty string, max 128 chars>` (required; missing/empty returns `400 Bad Request`)
  - Request:
    ```json
    {
      "items": [
        { "product_id": "uuid", "quantity": 2 }
      ]
    }
    ```
    - Orders are limited to at most `20` distinct items (`MAX_ORDER_ITEMS = 20`); duplicate `product_id`s are merged by summing quantities before counting distinct items, and exceeding `20` distinct items returns `422 Unprocessable Entity`.
    - Product metadata and prices are fetched from `catalog` concurrently within `CATALOG_FETCH_DEADLINE_SECONDS`.
  - **Idempotency & Concurrent `Idempotency-Key` Conflict Handling**:
    1. Compute `request_hash = sha256(canonical_sorted_items)`.
    2. Look up `SELECT ... FROM orders.orders WHERE user_id = :user_id AND idempotency_key = :key`:
       - If found and `request_hash` matches -> return `200 OK` with the existing order (no new order or side effects).
       - If found and `request_hash` differs -> return `409 Conflict`.
    3. Insert new order row (`status = "PENDING"`) and `order_items`.
    4. If a concurrent request with the same `(user_id, idempotency_key)` wins the insert first, PostgreSQL raises `IntegrityError` (`uq_orders_user_idempotency`). The losing request rolls back, re-reads the winning row by `(user_id, idempotency_key)`, returns `200 OK` with that order if `request_hash` matches, or returns `409 Conflict` if `request_hash` differs.
  - **Response Statuses & Payloads**:
    - **Confirmed order** (`status = "CONFIRMED"`): returns **`201 Created`** (or `200 OK` on idempotent replay) with the Order JSON (`status: "CONFIRMED"`, `payment_status: "SUCCEEDED"`, `stock_status: "COMMITTED"` or `"COMMIT_PENDING"` if commit recovery is pending, `failure_reason: null`).
    - **Insufficient stock** (`status = "FAILED"`): returns **`201 Created`** (or `200 OK` on idempotent replay) with the persisted Order JSON:
      ```json
      {
        "id": "uuid",
        "user_id": "uuid",
        "idempotency_key": "req-123",
        "status": "FAILED",
        "payment_status": "PENDING",
        "stock_status": "NONE",
        "event_status": "PUBLISHED",
        "total_amount_cents": 25800,
        "currency": "USD",
        "failure_reason": "insufficient_stock: Product Wireless Mechanical Keyboard has 1 available, requested 2",
        "items": [ ... ],
        "created_at": "2026-12-13T17:30:00Z",
        "updated_at": "2026-12-13T17:30:01Z"
      }
      ```
    - **Payment failed** (`status = "FAILED"`): returns **`201 Created`** (or `200 OK` on idempotent replay) with the persisted Order JSON (`status: "FAILED"`, `payment_status: "FAILED"`, `stock_status: "RELEASED"` or `"RELEASE_PENDING"` if release recovery is pending, `failure_reason: "payment_failed"`).
    - **Validation / Bad Input**: `400 Bad Request` (missing `Idempotency-Key`, empty items, unknown/inactive product).
    - **Idempotency payload conflict**: `409 Conflict` (same `Idempotency-Key` reused with a different item list).
  - **Frontend cart clearing & `PENDING` polling**: The frontend clears the cart (`DELETE /api/cart`) **only** when the order reaches `status === "CONFIRMED"`. If `POST /api/orders` (or a concurrent `Idempotency-Key` replay) returns `status === "PENDING"`, the frontend navigates to the order status view and polls `GET /api/orders/{order_id}` until `status` transitions to `CONFIRMED` (at which point it clears the cart) or `FAILED`. When `status === "FAILED"` (insufficient stock or failed payment), the frontend preserves the cart and displays `failure_reason` so the user can adjust quantities or retry with a fresh `Idempotency-Key`.

- **`GET /api/orders`**
  - Query params: `limit` (default `20`, max `100`), `offset` (default `0`).
  - Response `200 OK`: `{ "items": [ ... ], "total": 5, "limit": 20, "offset": 0 }` (scoped to `current_user.id`, newest first).

- **`GET /api/orders/{order_id}`**
  - Response `200 OK` (order object if owned by `current_user.id`) or `404 Not Found`.

---

## 5. Database Schemas

Each service connects to PostgreSQL using its own dedicated schema (`version_table_schema` in Alembic matches each service's schema).

### 5.1 Schema `catalog` (`services/catalog`)

- **`catalog.users`**
  - `id` `UUID` PK
  - `email` `VARCHAR(320)` NOT NULL UNIQUE
  - `password_hash` `VARCHAR(255)` NOT NULL
  - `full_name` `VARCHAR(200)` NOT NULL
  - `role` `VARCHAR(32)` NOT NULL DEFAULT `'customer'` (`'customer'` | `'admin'`)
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
  - `status` `VARCHAR(32)` NOT NULL (`RESERVED` | `COMMITTED` | `RELEASED`)
  - `created_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `updated_at` `TIMESTAMPTZ` NOT NULL DEFAULT `now()`
  - `committed_at` `TIMESTAMPTZ` NULL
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
  - `stock_status` `VARCHAR(32)` NOT NULL (`NONE` | `RESERVED` | `COMMIT_PENDING` | `COMMITTED` | `RELEASE_PENDING` | `RELEASED`)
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

### Worker Delivery, Metrics & DLQ Semantics

1. Worker runs an async SQS consumer loop alongside an HTTP server exposing `/health/live`, `/health/ready`, and `/metrics`.
2. Worker long-polls `SQS_QUEUE_URL` (`WaitTimeSeconds = SQS_WAIT_TIME_SECONDS`).
3. For each message, worker parses JSON and validates `event_id`, `event_type`, and `data.order_id`.
4. Worker starts a DB transaction and inserts into `notifications.processed_events` (`UNIQUE (event_id)`):
   - **Duplicate**: If `IntegrityError` on `event_id`, worker rolls back, logs a duplicate-ignored info message, increments `notification_messages_duplicate_total{event_type}`, and calls `delete_message` (already processed).
   - **New event**: Worker logs the confirmation/failure notification to `stdout` in JSON, commits the DB row, increments `notification_messages_processed_total{event_type}`, and **only after DB commit succeeds** calls `sqs.delete_message`.
5. **Failure handling**: On malformed JSON or any DB/processing/delete exception, worker rolls back the DB transaction, logs the error, increments `notification_messages_failed_total{reason}`, and **does not delete** the SQS message. Once SQS visibility timeout expires, SQS redelivers the message until the configured SQS redrive policy moves it to the Dead Letter Queue (DLQ).

---

## 7. Checkout Sequence & Failure / Recovery Paths

### 7.1 Conditional State-Transition Rule

Every transition out of `PENDING` in `orders.orders`—whether performed by a live checkout request or by the background recovery loop—**must** execute a conditional update:

```sql
UPDATE orders.orders
SET status = :new_status,
    payment_status = :payment_status,
    stock_status = :stock_status,
    event_status = :event_status,
    failure_reason = :failure_reason,
    updated_at = now()
WHERE id = :order_id
  AND status = 'PENDING'
RETURNING id;
```

- If `rowcount == 0`, another actor (e.g. stuck-order recovery) already finalized the order out of `PENDING`. The losing actor must **abort** further saga steps (`commit`, `release`, or event emission), reload the winning row, and return that state.
- Secondary state transitions (`COMMIT_PENDING -> COMMITTED`, `RELEASE_PENDING -> RELEASED`, `PENDING -> PUBLISHED` for `event_status`) are likewise conditional (`WHERE id = :order_id AND stock_status = 'COMMIT_PENDING'`, etc.) so live requests and recovery sweeps never double-transition.

### 7.2 Happy Path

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
    Order->>Order: UPDATE ... WHERE status='PENDING' -> status=CONFIRMED, stock=COMMIT_PENDING, event=PENDING
    Order->>Inv: POST /internal/inventory/commit (order_id)
    Inv-->>Order: 200 COMMITTED
    Order->>Order: UPDATE ... WHERE stock_status='COMMIT_PENDING' -> stock_status=COMMITTED
    Order->>SQS: SendMessage(ORDER_CONFIRMED, event_id)
    SQS-->>Order: 200 MessageId
    Order->>Order: UPDATE ... WHERE event_status='PENDING' -> event_status=PUBLISHED
    Order-->>FE: 201 Created (CONFIRMED)
    FE->>Cat: DELETE /api/cart (only on CONFIRMED)
    SQS->>Worker: ReceiveMessage(ORDER_CONFIRMED)
    Worker->>Worker: Insert notifications.processed_events + Log confirmation
    Worker->>SQS: DeleteMessage
```

### 7.3 Failure & Recovery Matrix

| Failure Scenario | Immediate Behavior | Durable State Left | Recovery Mechanism |
|---|---|---|---|
| **Duplicate `Idempotency-Key` (same payload)** | Lookup or `IntegrityError` re-read on `(user_id, idempotency_key)` | Existing order untouched | Returns existing order (`200 OK`); never creates a second order |
| **Duplicate `Idempotency-Key` (different payload)** | Hash mismatch detected | Existing order untouched | Returns `409 Conflict` |
| **Concurrent checkouts for last item** | `inventory` locks `stock_items` in sorted `product_id` order (`FOR UPDATE`) | Winner gets `RESERVED`; loser gets `409` | Loser conditionally transitions `PENDING -> FAILED` (`insufficient_stock`), `stock_status=NONE`, publishes `ORDER_FAILED`; returns `201` with `FAILED` order (cart preserved) |
| **Inventory `reserve` times out / 5xx after retries** | Unknown if `inventory` committed reservation | Conditionally transitions `PENDING -> FAILED`, `stock_status=RELEASE_PENDING`, `event_status=PENDING` | Recovery calls `POST /internal/inventory/release` (releases if reserved or writes `RELEASED` tombstone) -> `stock_status=RELEASED` |
| **Simulated payment fails** | Conditionally transitions `PENDING -> FAILED`, `payment_status=FAILED`, `stock_status=RELEASE_PENDING`, `event_status=PENDING`; calls `release(order_id)` | If release succeeds: `stock_status=RELEASED`; if release fails: stays `RELEASE_PENDING` | Recovery loop retries `release(order_id)` until `RELEASED`; frontend preserves cart |
| **`inventory/commit` fails after order `CONFIRMED`** | Logged as error; order stays `status=CONFIRMED`, `stock_status=COMMIT_PENDING`; client still receives `201` `CONFIRMED` | `stock_status=COMMIT_PENDING` | Background recovery sweeps `stock_status=COMMIT_PENDING` with `FOR UPDATE SKIP LOCKED` and retries `POST /internal/inventory/commit` until `COMMITTED` |
| **Stock release fails after payment failure** | Logged as error; order stays `FAILED` with `stock_status=RELEASE_PENDING` | `stock_status=RELEASE_PENDING` | Background recovery sweeps `stock_status=RELEASE_PENDING` with `FOR UPDATE SKIP LOCKED` and retries `POST /internal/inventory/release` until `RELEASED` |
| **Order process crashes mid-saga (`PENDING`)** | Order remains `status=PENDING` | `status=PENDING` with `updated_at < now() - ORDER_STUCK_TIMEOUT_SECONDS` (strictly > worst-case saga time) | Background recovery executes `UPDATE ... WHERE status='PENDING'` -> `FAILED` (`saga_timeout_recovered`), `stock_status=RELEASE_PENDING`, `event_status=PENDING`, then releases stock |
| **Live checkout races with stuck-order recovery** | One wins `UPDATE ... WHERE status='PENDING'` (`rowcount=1`), loser gets `rowcount=0` | Only winner's transition is persisted | Loser aborts remaining saga steps (`commit`/`release`/SQS) and reloads persisted state |
| **SQS publish fails on `CONFIRMED` (or `FAILED`) order** | Order commit already succeeded (`event_status=PENDING`); client still receives response | `event_status=PENDING` | Background recovery sweeps `event_status=PENDING`, republishes to SQS with the same `event_id`, and sets `event_status=PUBLISHED` |
| **Worker crashes after DB commit, before `DeleteMessage`** | SQS visibility timeout expires and redelivers message | `event_id` exists in `notifications.processed_events` | Worker catches `IntegrityError`, increments `notification_messages_duplicate_total`, and calls `DeleteMessage` |
| **Worker fails to process message (DB down / bad payload)** | Exception caught, DB rolled back, `notification_messages_failed_total` incremented, `DeleteMessage` NOT called | Nothing committed | SQS redelivers up to `maxReceiveCount` and moves to DLQ via redrive policy |
