# ShopSphere — CI Lint & Test Commands

Exact lint and test commands for every service in the monorepo.

---

## 1. Lint (Repo-wide)

Configuration lives at [ruff.toml](../ruff.toml) (`target-version = "py312"`).

```bash
pip install ruff==0.8.6
ruff check .
```

---

## 2. `services/inventory`

- **Backing requirement**: PostgreSQL (e.g. `shop_test` database).
- **Install & test**:
  ```bash
  cd services/inventory
  python -m venv .venv
  .venv/bin/pip install -r requirements-dev.txt
  TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:5432/shop_test" \
  .venv/bin/pytest -v
  ```

---

## 3. `services/catalog`

- **Backing requirements**: PostgreSQL (`catalog_test` database) and Redis (dedicated DB index, e.g. `/1`).
- **Install & test**:
  ```bash
  cd services/catalog
  python -m venv .venv
  .venv/bin/pip install -r requirements-dev.txt
  TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test" \
  TEST_REDIS_URL="redis://127.0.0.1:6379/1" \
  .venv/bin/pytest -v
  ```

---

## 4. `services/order`

- **Backing requirements**:
  - PostgreSQL (`order_test`, plus `catalog_test` and `shop_test` for `test_e2e_catalog_inventory_order.py`).
  - Redis (`redis://127.0.0.1:6379/1` for the E2E `catalog` subprocess).
  - ElasticMQ / SQS (`http://127.0.0.1:9324`).
  - `services/catalog/.venv` and `services/inventory/.venv` must be installed before running the E2E test (`test_e2e_catalog_inventory_order.py` runs `alembic upgrade head`, `python -m app.seed`, and `uvicorn` for both).
- **Install & test**:
  ```bash
  cd services/order
  python -m venv .venv
  .venv/bin/pip install -r requirements-dev.txt
  TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:5432/order_test" \
  TEST_CATALOG_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:5432/catalog_test" \
  TEST_INVENTORY_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:5432/shop_test" \
  TEST_REDIS_URL="redis://127.0.0.1:6379/1" \
  TEST_SQS_ENDPOINT_URL="http://127.0.0.1:9324" \
  .venv/bin/pytest -v
  ```

---

## 5. `services/notification-worker`

- **Backing requirements**: PostgreSQL (`notification_test` database) and ElasticMQ / SQS (`http://127.0.0.1:9324`).
- **Install & test**:
  ```bash
  cd services/notification-worker
  python -m venv .venv
  .venv/bin/pip install -r requirements-dev.txt
  TEST_DATABASE_URL="postgresql+asyncpg://postgres:test@127.0.0.1:5432/notification_test" \
  TEST_SQS_ENDPOINT_URL="http://127.0.0.1:9324" \
  .venv/bin/pytest -v
  ```

---

## 6. `frontend`

- **Install & test** (uses `pytest` from any service `.venv` or CI Python environment):
  ```bash
  pytest -v frontend/tests/test_frontend.py
  ```
