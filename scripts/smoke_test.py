#!/usr/bin/env python3
"""End-to-end ShopSphere smoke test using only the Python standard library."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any


def _request(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> tuple[int, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    req_headers: dict[str, str] = {
        "Accept": "application/json",
        "X-Request-ID": str(uuid.uuid4()),
    }
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    if headers:
        req_headers.update(headers)

    data_bytes: bytes | None = None
    if body is not None:
        req_headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw else None
            return resp.status, parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = raw
        return exc.code, parsed


def run_smoke_test(base_url: str, expect_failure: bool, poll_timeout: float) -> int:
    email = f"smoke-{uuid.uuid4().hex[:12]}@example.com"
    password = "SmokeTestPassword123!"

    # Step 1: Register unique user
    status, reg_data = _request(
        base_url,
        "POST",
        "/api/auth/register",
        body={"email": email, "password": password, "full_name": "Smoke Tester"},
    )
    if status != 201 or not isinstance(reg_data, dict) or not reg_data.get("access_token"):
        print(f"[FAIL] Step 1 Register user: status={status} body={reg_data}")
        return 1
    token = reg_data["access_token"]
    print(f"[PASS] Step 1 Registered user {email}")

    # Step 2: List products
    status, prod_data = _request(base_url, "GET", "/api/products?limit=20", token=token)
    items = prod_data.get("items", []) if isinstance(prod_data, dict) else []
    if status != 200 or not items:
        print(f"[FAIL] Step 2 List products: status={status} body={prod_data}")
        return 1
    product = items[0]
    product_id = product["id"]
    print(f"[PASS] Step 2 Listed {len(items)} products; selected {product.get('sku', product_id)}")

    # Step 3: Add to cart
    status, cart_data = _request(
        base_url,
        "POST",
        "/api/cart/items",
        token=token,
        body={"product_id": product_id, "quantity": 1},
    )
    cart_items = cart_data.get("items", []) if isinstance(cart_data, dict) else []
    if status != 200 or not any(i.get("product_id") == product_id for i in cart_items):
        print(f"[FAIL] Step 3 Add to cart: status={status} body={cart_data}")
        return 1
    print(f"[PASS] Step 3 Added product {product_id} to cart")

    # Step 4: Checkout with Idempotency-Key
    idem_key = str(uuid.uuid4())
    order_payload = {"items": [{"product_id": product_id, "quantity": 1}]}
    status, order_1 = _request(
        base_url,
        "POST",
        "/api/orders",
        token=token,
        headers={"Idempotency-Key": idem_key},
        body=order_payload,
    )
    if status not in (200, 201) or not isinstance(order_1, dict) or not order_1.get("id"):
        print(f"[FAIL] Step 4 Checkout: status={status} body={order_1}")
        return 1
    order_id = order_1["id"]
    print(f"[PASS] Step 4 Checkout created order {order_id} (status={order_1.get('status')})")

    # Step 5: Repeat checkout with same Idempotency-Key
    status, order_2 = _request(
        base_url,
        "POST",
        "/api/orders",
        token=token,
        headers={"Idempotency-Key": idem_key},
        body=order_payload,
    )
    if status != 200 or not isinstance(order_2, dict) or order_2.get("id") != order_id:
        print(f"[FAIL] Step 5 Idempotent repeat: status={status} body={order_2}")
        return 1
    print(f"[PASS] Step 5 Repeated Idempotency-Key returned same order {order_id}")

    # Step 6: Poll until final status
    deadline = time.monotonic() + poll_timeout
    current_order = order_2
    polls = 0
    while current_order.get("status") == "PENDING":
        if time.monotonic() >= deadline:
            print(f"[FAIL] Step 6 Poll order {order_id}: timed out still PENDING")
            return 1
        time.sleep(0.5)
        polls += 1
        status, polled = _request(base_url, "GET", f"/api/orders/{order_id}", token=token)
        if status != 200 or not isinstance(polled, dict):
            print(f"[FAIL] Step 6 Poll order {order_id}: status={status} body={polled}")
            return 1
        current_order = polled
    print(f"[PASS] Step 6 Order {order_id} reached final status {current_order.get('status')} (polls={polls})")

    # Step 7: Assert expected outcome
    expected = "FAILED" if expect_failure else "CONFIRMED"
    actual = current_order.get("status")
    if actual != expected:
        print(
            f"[FAIL] Step 7 Expected {expected}, got {actual} "
            f"(failure_reason={current_order.get('failure_reason')})"
        )
        return 1

    if not expect_failure:
        _request(base_url, "DELETE", "/api/cart", token=token)
    print(f"[PASS] Step 7 Verified final order status is {actual}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ShopSphere end-to-end smoke test")
    parser.add_argument(
        "--base-url",
        default=os.getenv("BASE_URL", "http://localhost:8080"),
        help="Base URL of Nginx/ShopSphere entrypoint (default: env BASE_URL or http://localhost:8080)",
    )
    parser.add_argument(
        "--expect-failure",
        action="store_true",
        help="Expect final order status to be FAILED (e.g. when PAYMENT_FAILURE_RATE=1)",
    )
    parser.add_argument(
        "--poll-timeout",
        type=float,
        default=float(os.getenv("POLL_TIMEOUT_SECONDS", "30")),
        help="Seconds to poll a PENDING order before failing (default: 30)",
    )
    args = parser.parse_args()

    try:
        return run_smoke_test(args.base_url, args.expect_failure, args.poll_timeout)
    except Exception as exc:
        print(f"[FAIL] Unexpected smoke test error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
