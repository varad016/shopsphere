# ShopSphere k6 Load Test

Ramping load test in [checkout.js](checkout.js) exercising the core ShopSphere customer flow (`register`/`login` -> `browse products` -> `product detail` -> `add to cart` -> `checkout` with a unique `Idempotency-Key` per iteration).

## Prerequisites

- [k6](https://k6.io/) installed locally.
- ShopSphere services (`catalog`, `inventory`, `order`, `notification-worker`, Nginx frontend) running and migrated.
- Catalog and inventory seeded (`python -m app.seed`), with enough stock available for the planned test duration and VU count (or update stock via `PUT /internal/inventory/stock/{product_id}` before large runs).

## Configuration (Environment Variables)

| Variable | Default | Description |
|---|---|---|
| `BASE_URL` | `http://localhost:8080` | Base URL of Nginx / storefront entrypoint |
| `START_VUS` | `1` | Initial virtual user count |
| `TARGET_VUS` | `10` | Peak virtual users during steady state |
| `RAMP_UP_DURATION` | `30s` | Ramp-up stage duration |
| `STEADY_DURATION` | `1m` | Steady-state stage duration |
| `RAMP_DOWN_DURATION` | `15s` | Ramp-down stage duration |
| `P95_THRESHOLD_MS` | `500` | `http_req_duration` p95 threshold in milliseconds |
| `ERROR_RATE_THRESHOLD` | `0.01` | `http_req_failed` rate threshold (`< 1%`) |
| `ORDER_QUANTITY` | `1` | Quantity ordered per checkout iteration |
| `THINK_TIME_SECONDS` | `0.5` | Pause between iterations per VU |

## Running

Default ramp (`1 -> 10 -> 0` VUs):

```bash
k6 run k6/checkout.js
```

Custom target URL and load profile:

```bash
k6 run \
  -e BASE_URL=http://localhost:8080 \
  -e TARGET_VUS=25 \
  -e RAMP_UP_DURATION=20s \
  -e STEADY_DURATION=2m \
  -e RAMP_DOWN_DURATION=15s \
  k6/checkout.js
```
