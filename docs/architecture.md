# ShopSphere — Architecture & Failure Modes

This document provides a visual overview of ShopSphere's components, the end-to-end checkout sequence, and how each failure mode behaves and recovers. For exact endpoint payloads, DDL, and configuration contracts, see [docs/design.md](design.md).

---

## 1. Component Architecture

```mermaid
flowchart LR
    Browser["Browser (HTML/CSS/JS)"] -->|"Relative /api/* & static files"| Nginx["Nginx Reverse Proxy (:80)"]
    Nginx -->|"/api/auth, /api/products, /api/cart"| Catalog["Catalog Service (:8001)"]
    Nginx -->|"/api/orders"| Order["Order Service (:8002)"]

    Catalog -->|"Products & Users (schema: catalog)"| PG[("PostgreSQL (:5432)")]
    Catalog -->|"Product cache & atomic cart"| Redis[("Redis (:6379)")]

    Order -->|"Orders & Outbox (schema: orders)"| PG
    Order -->|"GET /api/products/{id} (concurrent + deadline)"| Catalog
    Order -->|"POST /internal/inventory/{reserve,commit,release}"| Inventory["Inventory Service (:8003, internal only)"]
    Order -->|"ORDER_CONFIRMED / ORDER_FAILED"| SQS["AWS SQS / ElasticMQ"]

    Inventory -->|"Stock & Reservations (schema: inventory)"| PG

    SQS -->|"Long poll ReceiveMessage"| Worker["Notification Worker (:8004)"]
    SQS -.->|"maxReceiveCount exceeded"| DLQ["Dead Letter Queue (DLQ)"]
    Worker -->|"Deduplication (schema: notifications)"| PG
```

Key isolation boundaries:
- **Network**: `services/inventory` is internal-only; Nginx returns `404` for `/internal/` and has no inventory upstream.
- **Data**: Every service owns an isolated PostgreSQL schema (`catalog`, `inventory`, `orders`, `notifications`) and never reads another service's tables.
- **Observability**: Every HTTP service and `notification-worker` exposes `/health/live`, `/health/ready`, and `/metrics`, and propagates `X-Request-ID` across HTTP and SQS boundaries.

---

## 2. Checkout Sequence (Happy Path)

```mermaid
sequenceDiagram
    actor User
    participant FE as Frontend / Nginx
    participant Order as Order Service
    participant Cat as Catalog Service
    participant Inv as Inventory Service
    participant SQS as AWS SQS / ElasticMQ
    participant Worker as Notification Worker

    User->>FE: Click Place Order (1 Idempotency-Key per attempt)
    FE->>Order: POST /api/orders (JWT, Idempotency-Key, items)
    Order->>Order: Check (user_id, idempotency_key) uniqueness
    Order->>Cat: Concurrent GET /api/products/{id} within deadline
    Cat-->>Order: Authoritative prices & names
    Order->>Order: Commit Order (status=PENDING, stock=NONE, event=NONE)
    Order->>Inv: POST /internal/inventory/reserve (order_id, items)
    Inv->>Inv: Lock stock_items ORDER BY product_id FOR UPDATE; reserve
    Inv-->>Order: 200 RESERVED
    Order->>Order: Simulate payment (PAYMENT_FAILURE_RATE) -> SUCCEEDED
    Order->>Order: UPDATE orders WHERE status='PENDING' -> CONFIRMED, stock=COMMIT_PENDING, event=PENDING
    Order->>Inv: POST /internal/inventory/commit (order_id)
    Inv-->>Order: 200 COMMITTED
    Order->>Order: UPDATE orders WHERE stock_status='COMMIT_PENDING' -> COMMITTED
    Order->>SQS: SendMessage(ORDER_CONFIRMED, event_id) off event loop
    SQS-->>Order: 200 MessageId
    Order->>Order: UPDATE orders WHERE event_status='PENDING' -> PUBLISHED
    Order-->>FE: 201 Created (CONFIRMED)
    FE->>Cat: DELETE /api/cart (only after CONFIRMED)
    SQS->>Worker: ReceiveMessage(ORDER_CONFIRMED)
    Worker->>Worker: INSERT ... ON CONFLICT (event_id) DO NOTHING + Log JSON notification
    Worker->>SQS: DeleteMessage (only after DB commit)
```

---

## 3. Failure Modes (What Happens and Why)

### 3.1 Payment Fails
- **What happens**:
  1. `order` has already persisted the `PENDING` order and reserved stock (`RESERVED`) in `inventory`.
  2. When simulated payment fails (controlled by `PAYMENT_FAILURE_RATE`), `order` increments `order_payment_failures_total` and executes a conditional update (`WHERE status = 'PENDING'`) setting `status = 'FAILED'`, `payment_status = 'FAILED'`, `stock_status = 'RELEASE_PENDING'`, `event_status = 'PENDING'`, and `failure_reason = 'payment_failed'`.
  3. `order` calls `POST /internal/inventory/release` (`order_id`) with retries and exponential backoff. On `200 OK`, `inventory` restores `available` and sets the reservation to `RELEASED`; `order` updates `stock_status = 'RELEASED'`.
  4. `order` publishes `ORDER_FAILED` to SQS (`event_status = 'PUBLISHED'`) and returns `201 Created` (`status: "FAILED"`).
  5. If the `release` HTTP call fails after retries, `order` leaves `stock_status = 'RELEASE_PENDING'`, and the background recovery loop sweeps `RELEASE_PENDING` rows (`FOR UPDATE SKIP LOCKED`) until `inventory/release` succeeds.
  6. The frontend does **not** clear the cart on `FAILED` and displays `failure_reason` to the user.
- **Why**: Recording `RELEASE_PENDING` before calling `inventory/release` ensures a transient network failure or process crash cannot leak reserved stock—multiple `order` replicas can safely retry `release(order_id)` idempotently.

### 3.2 Inventory Timeout
- **What happens**:
  1. During `POST /internal/inventory/reserve`, `order`'s `httpx` client retries on timeouts and `5xx` errors up to `HTTP_MAX_RETRIES` with exponential backoff.
  2. If all retries time out or fail, the outcome at `inventory` is **uncertain** (`inventory` may have committed the reservation right before the response timed out, or may never have received it).
  3. `order` conditionally transitions `PENDING -> FAILED` with `stock_status = 'RELEASE_PENDING'`, `event_status = 'PENDING'`, and `failure_reason = 'inventory_unavailable: ...'`.
  4. `order` immediately attempts a best-effort `POST /internal/inventory/release`; if that also fails, the recovery loop retries `release(order_id)`.
  5. On `release(order_id)`, if `inventory` had actually reserved the stock, it restores `available` and marks the reservation `RELEASED`. If `inventory` never received the `reserve`, it inserts a `RELEASED` tombstone for `order_id`, so any delayed in-flight `reserve` packet arriving later is rejected with `409 Conflict`.
- **Why**: Treating reserve timeouts as uncertain (`RELEASE_PENDING`) combined with `RELEASED` tombstones prevents both ghost reservations and out-of-order late reservations from silently draining inventory.

### 3.3 SQS Down
- **What happens**:
  1. After payment succeeds (`CONFIRMED`) or fails (`FAILED`), `order` commits the order state with `event_status = 'PENDING'` and a pre-generated `event_id` **before** calling SQS.
  2. `SqsPublisher.publish_order_event` runs `boto3` `send_message` off the asyncio event loop (`asyncio.to_thread`). If SQS is unreachable or returns an error, `order` logs the failure and leaves `event_status = 'PENDING'`.
  3. The HTTP checkout request still returns the committed `CONFIRMED` (or `FAILED`) order to the user—it never rolls back a paid order because SQS was temporarily unavailable.
  4. Once SQS recovers, the background recovery loop claims `event_status = 'PENDING'` orders via `FOR UPDATE SKIP LOCKED`, republishes the exact same `event_id` to SQS, and conditionally sets `event_status = 'PUBLISHED'`.
- **Why**: Persisting `event_status = 'PENDING'` inside the order transaction acts as a durable transactional outbox, decoupling customer checkout availability from SQS availability while guaranteeing at-least-once event delivery.

### 3.4 Duplicate Message
- **What happens**:
  1. Duplicate SQS deliveries can happen when SQS delivers at-least-once, when a worker crashes after committing to PostgreSQL but before `DeleteMessage`, or when recovery/retries overlap.
  2. Every `notification-worker` message execution runs `INSERT INTO notifications.processed_events (...) VALUES (...) ON CONFLICT (event_id) DO NOTHING RETURNING id` backed by a `UNIQUE (event_id)` constraint.
  3. If two worker replicas receive duplicates concurrently, PostgreSQL serializes the `event_id` insert: the winner commits and logs the customer notification (`notification_messages_processed_total`), while the duplicate gets `None` from `RETURNING id`, logs an ignored duplicate (`notification_messages_duplicate_total`), and calls `DeleteMessage` to clear the duplicate from SQS.
  4. If a message is malformed JSON or PostgreSQL is unreachable, the worker rolls back, increments `notification_messages_failed_total`, and does **not** call `DeleteMessage`, allowing SQS visibility timeout and redrive policy to move poison messages to the DLQ after `maxReceiveCount`.
- **Why**: Database-enforced deduplication on `event_id` plus delete-after-commit guarantees no duplicate notifications are sent across restarts or replicas, while transient failures are retried and permanent failures route to the DLQ.

### 3.5 Stuck Order
- **What happens**:
  1. If an `order` instance crashes mid-saga after inserting a `PENDING` order, the order remains in `status = 'PENDING'` with a stale `updated_at`.
  2. `ORDER_STUCK_TIMEOUT_SECONDS` (default `120s`) is validated at startup to strictly exceed `worst_case_saga_seconds` (catalog deadline + inventory retry budget + payment delay + margin) so healthy slow requests are never prematurely timed out.
  3. The background recovery loop scans for `status = 'PENDING' AND updated_at < now() - ORDER_STUCK_TIMEOUT_SECONDS` using `FOR UPDATE SKIP LOCKED`, then executes a conditional update (`WHERE id = :id AND status = 'PENDING'`) setting `status = 'FAILED'`, `stock_status = 'RELEASE_PENDING'`, `event_status = 'PENDING'`, and `failure_reason = 'saga_timeout_recovered'`.
  4. Subsequent recovery passes in the same sweep release any reserved stock (`inventory/release`) and publish `ORDER_FAILED` to SQS.
  5. If a slow live checkout races with recovery, both execute `UPDATE ... WHERE status = 'PENDING'`: only one gets `rowcount == 1`. If recovery wins, the live request sees `rowcount == 0`, aborts `inventory/commit` and `ORDER_CONFIRMED`, and returns the persisted `FAILED` order; meanwhile, the frontend polls `GET /api/orders/{id}` while `PENDING` until the final status arrives.
- **Why**: Comparing `ORDER_STUCK_TIMEOUT_SECONDS > worst_case_saga_seconds` minimizes false-positive timeouts, and conditional `WHERE status = 'PENDING'` transitions make any residual race strictly single-winner with zero split-brain state.
