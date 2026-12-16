import http from "k6/http";
import { check, fail, sleep } from "k6";

const BASE_URL = (__ENV.BASE_URL || "http://localhost:8080").replace(/\/+$/, "");
const START_VUS = Number.parseInt(__ENV.START_VUS || "1", 10);
const TARGET_VUS = Number.parseInt(__ENV.TARGET_VUS || "10", 10);
const RAMP_UP_DURATION = __ENV.RAMP_UP_DURATION || "30s";
const STEADY_DURATION = __ENV.STEADY_DURATION || "1m";
const RAMP_DOWN_DURATION = __ENV.RAMP_DOWN_DURATION || "15s";
const P95_THRESHOLD_MS = __ENV.P95_THRESHOLD_MS || "500";
const ERROR_RATE_THRESHOLD = __ENV.ERROR_RATE_THRESHOLD || "0.01";
const ORDER_QUANTITY = Number.parseInt(__ENV.ORDER_QUANTITY || "1", 10);
const THINK_TIME_SECONDS = Number.parseFloat(__ENV.THINK_TIME_SECONDS || "0.5");

export const options = {
  scenarios: {
    checkout_ramp: {
      executor: "ramping-vus",
      startVUs: START_VUS,
      stages: [
        { duration: RAMP_UP_DURATION, target: TARGET_VUS },
        { duration: STEADY_DURATION, target: TARGET_VUS },
        { duration: RAMP_DOWN_DURATION, target: 0 },
      ],
      gracefulRampDown: "10s",
    },
  },
  thresholds: {
    http_req_duration: [`p(95)<${P95_THRESHOLD_MS}`],
    http_req_failed: [`rate<${ERROR_RATE_THRESHOLD}`],
  },
};

let vuUser = null;

function requestHeaders(token, extra) {
  const headers = {
    "Content-Type": "application/json",
    "X-Request-ID": `k6-${__VU}-${__ITER}-${Date.now()}`,
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (extra) {
    Object.assign(headers, extra);
  }
  return headers;
}

function ensureAuthenticated() {
  if (!vuUser) {
    const email = `k6-vu${__VU}-${Date.now()}@example.com`;
    const password = "K6LoadTestPassword123!";
    const regResp = http.post(
      `${BASE_URL}/api/auth/register`,
      JSON.stringify({ email, password, full_name: `K6 VU ${__VU}` }),
      { headers: requestHeaders(null), tags: { step: "register" } }
    );
    const regOk = check(regResp, {
      "register returns 201": (r) => r.status === 201,
      "register has token": (r) => Boolean(r.json("access_token")),
    });
    if (!regOk) {
      fail(`Register failed with status ${regResp.status}: ${regResp.body}`);
    }
    vuUser = {
      email,
      password,
      token: regResp.json("access_token"),
    };
    return vuUser.token;
  }

  const loginResp = http.post(
    `${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: vuUser.email, password: vuUser.password }),
    { headers: requestHeaders(null), tags: { step: "login" } }
  );
  const loginOk = check(loginResp, {
    "login returns 200": (r) => r.status === 200,
    "login has token": (r) => Boolean(r.json("access_token")),
  });
  if (!loginOk) {
    fail(`Login failed with status ${loginResp.status}: ${loginResp.body}`);
  }
  vuUser.token = loginResp.json("access_token");
  return vuUser.token;
}

export default function () {
  const token = ensureAuthenticated();

  // 1. Browse products list
  const listResp = http.get(`${BASE_URL}/api/products?limit=20`, {
    headers: requestHeaders(token),
    tags: { step: "browse_list" },
  });
  const listOk = check(listResp, {
    "products list returns 200": (r) => r.status === 200,
    "products list non-empty": (r) => (r.json("items") || []).length > 0,
  });
  if (!listOk) {
    sleep(THINK_TIME_SECONDS);
    return;
  }

  const items = listResp.json("items");
  const chosen = items[(__VU + __ITER) % items.length];
  const productId = chosen.id;

  // 2. Browse product detail
  const detailResp = http.get(`${BASE_URL}/api/products/${productId}`, {
    headers: requestHeaders(token),
    tags: { step: "browse_detail" },
  });
  check(detailResp, {
    "product detail returns 200": (r) => r.status === 200,
  });

  // 3. Add item to cart
  const cartResp = http.post(
    `${BASE_URL}/api/cart/items`,
    JSON.stringify({ product_id: productId, quantity: ORDER_QUANTITY }),
    { headers: requestHeaders(token), tags: { step: "cart_add" } }
  );
  check(cartResp, {
    "add to cart returns 200": (r) => r.status === 200,
  });

  // 4. Checkout with unique Idempotency-Key per iteration
  const idempotencyKey = `k6-${__VU}-${__ITER}-${Date.now()}-${Math.random()
    .toString(36)
    .slice(2, 10)}`;
  const orderResp = http.post(
    `${BASE_URL}/api/orders`,
    JSON.stringify({ items: [{ product_id: productId, quantity: ORDER_QUANTITY }] }),
    {
      headers: requestHeaders(token, { "Idempotency-Key": idempotencyKey }),
      tags: { step: "checkout" },
    }
  );
  const orderOk = check(orderResp, {
    "checkout returns 201 or 200": (r) => r.status === 201 || r.status === 200,
    "checkout returned order id": (r) => Boolean(r.json("id")),
  });

  if (orderOk && orderResp.json("status") === "CONFIRMED") {
    http.del(`${BASE_URL}/api/cart`, null, {
      headers: requestHeaders(token),
      tags: { step: "cart_clear" },
    });
  }

  sleep(THINK_TIME_SECONDS);
}
