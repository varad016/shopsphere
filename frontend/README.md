# ShopSphere Frontend & Nginx (`frontend/`)

Plain HTML, CSS, and JavaScript storefront served behind Nginx using the official Nginx container image's `/etc/nginx/templates/default.conf.template` mechanism.

## Pages

- `index.html` — Product listing with search, category filter, pagination, and add-to-cart
- `product.html` — Product detail view (`?id=<uuid>`)
- `cart.html` — Redis-backed shopping cart management
- `checkout.html` — Idempotent checkout with `Idempotency-Key` reuse on retry, `PENDING` order polling, cart clearing only on `CONFIRMED`, and failure reason display on `FAILED`
- `order.html` — Live order status view (`?id=<uuid>`) polling while `PENDING`
- `orders.html` — Order history
- `login.html` — Login & Registration

## Security & Routing

- All API requests use relative `/api/...` paths only.
- No frameworks, build step, external CDNs, or inline scripts.
- All server data is rendered safely via `textContent`.
- `nginx.conf.template` enforces strict CSP (`script-src 'self'`), security headers, gzip compression, `/healthz`, and proxies:
  - `/api/auth`, `/api/products`, `/api/cart` -> `${CATALOG_UPSTREAM}`
  - `/api/orders` -> `${ORDER_UPSTREAM}`
  - `inventory` (`/internal/*`) is never exposed.

## Nginx Template Environment Variables

- `CATALOG_UPSTREAM` (e.g. `catalog:8001`)
- `ORDER_UPSTREAM` (e.g. `order:8002`)

Mount `frontend/` static files to `/usr/share/nginx/html` and `frontend/nginx.conf.template` to `/etc/nginx/templates/default.conf.template`.
