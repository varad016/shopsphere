(function (global) {
  "use strict";

  const TOKEN_KEY = "shopsphere_token";
  const USER_KEY = "shopsphere_user";

  function getToken() {
    return localStorage.getItem(TOKEN_KEY) || "";
  }

  function getStoredUser() {
    const raw = localStorage.getItem(USER_KEY);
    if (!raw) {
      return null;
    }
    try {
      return JSON.parse(raw);
    } catch (_err) {
      return null;
    }
  }

  function setSession(token, user) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  }

  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  }

  function formatPrice(cents, currency) {
    const amount = Number(cents || 0) / 100;
    try {
      return new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: currency || "USD",
      }).format(amount);
    } catch (_err) {
      return "$" + amount.toFixed(2);
    }
  }

  function formatDate(isoString) {
    if (!isoString) {
      return "-";
    }
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) {
      return isoString;
    }
    return date.toLocaleString();
  }

  function safeImageUrl(url) {
    if (typeof url === "string" && url.startsWith("/") && !url.startsWith("//")) {
      return url;
    }
    return "/assets/placeholder.svg";
  }

  function extractErrorMessage(payload, fallback) {
    if (!payload) {
      return fallback;
    }
    if (typeof payload.detail === "string") {
      return payload.detail;
    }
    if (Array.isArray(payload.detail)) {
      return payload.detail
        .map(function (item) {
          return item && item.msg ? item.msg : JSON.stringify(item);
        })
        .join("; ");
    }
    if (payload.detail && typeof payload.detail === "object") {
      return JSON.stringify(payload.detail);
    }
    return fallback;
  }

  function createRequestId() {
    if (global.crypto && typeof global.crypto.randomUUID === "function") {
      return global.crypto.randomUUID();
    }
    return "req-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  async function apiFetch(path, options) {
    if (typeof path !== "string" || !path.startsWith("/api/")) {
      throw new Error("Only relative /api/... paths are permitted");
    }

    const opts = options ? Object.assign({}, options) : {};
    const headers = Object.assign(
      { "X-Request-ID": createRequestId() },
      opts.headers || {}
    );

    const token = getToken();
    if (token && !headers.Authorization) {
      headers.Authorization = "Bearer " + token;
    }
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    opts.headers = headers;

    const response = await fetch(path, opts);
    if (response.status === 204) {
      return { ok: true, status: 204, data: null };
    }

    let data = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      try {
        data = await response.json();
      } catch (_err) {
        data = null;
      }
    }

    if (!response.ok) {
      if (
        response.status === 401 &&
        !path.startsWith("/api/auth/login") &&
        !path.startsWith("/api/auth/register")
      ) {
        clearSession();
      }
      const err = new Error(extractErrorMessage(data, "Request failed (" + response.status + ")"));
      err.status = response.status;
      err.data = data;
      throw err;
    }

    return { ok: true, status: response.status, data: data };
  }

  global.ShopApi = {
    getToken: getToken,
    getStoredUser: getStoredUser,
    setSession: setSession,
    clearSession: clearSession,
    formatPrice: formatPrice,
    formatDate: formatDate,
    safeImageUrl: safeImageUrl,
    createRequestId: createRequestId,
    apiFetch: apiFetch,
  };
})(window);
