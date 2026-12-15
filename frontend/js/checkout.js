(function (global) {
  "use strict";

  const ATTEMPT_STORAGE_KEY = "shopsphere_checkout_attempt";

  document.addEventListener("DOMContentLoaded", function () {
    global.ShopUI.renderHeader("cart");
    if (!global.ShopUI.requireAuthOrRedirect()) {
      return;
    }

    const banner = document.getElementById("checkout-banner");
    const emptyBox = document.getElementById("checkout-empty");
    const panel = document.getElementById("checkout-panel");
    const tbody = document.getElementById("checkout-tbody");
    const totalEl = document.getElementById("checkout-total");
    const keyDisplay = document.getElementById("idempotency-key-display");
    const placeOrderBtn = document.getElementById("place-order-btn");
    const newAttemptBtn = document.getElementById("new-attempt-btn");
    const failedOrderLink = document.getElementById("failed-order-link");

    let currentCart = null;
    let currentIdempotencyKey = "";

    function computeCartSignature(items) {
      return items
        .map(function (item) {
          return String(item.product_id) + ":" + String(item.quantity);
        })
        .sort()
        .join("|");
    }

    function getOrCreateAttemptKey(signature, forceNew) {
      if (!forceNew) {
        try {
          const raw = sessionStorage.getItem(ATTEMPT_STORAGE_KEY);
          if (raw) {
            const parsed = JSON.parse(raw);
            if (parsed && parsed.signature === signature && parsed.key) {
              return parsed.key;
            }
          }
        } catch (_err) {
          // ignore storage parse error
        }
      }
      const nextKey = global.ShopApi.createRequestId();
      try {
        sessionStorage.setItem(
          ATTEMPT_STORAGE_KEY,
          JSON.stringify({ signature: signature, key: nextKey })
        );
      } catch (_err) {
        // ignore storage quota error
      }
      return nextKey;
    }

    function clearAttemptKey() {
      try {
        sessionStorage.removeItem(ATTEMPT_STORAGE_KEY);
      } catch (_err) {
        // ignore
      }
    }

    function renderSummary(cart) {
      const items = (cart && cart.items) || [];
      if (items.length === 0) {
        panel.classList.add("hidden");
        emptyBox.classList.remove("hidden");
        return;
      }

      emptyBox.classList.add("hidden");
      panel.classList.remove("hidden");
      currentCart = cart;

      const sig = computeCartSignature(items);
      currentIdempotencyKey = getOrCreateAttemptKey(sig, false);
      keyDisplay.textContent = currentIdempotencyKey;

      tbody.replaceChildren();
      items.forEach(function (item) {
        const tr = document.createElement("tr");
        tr.appendChild(global.ShopUI.el("td", "", item.name));
        tr.appendChild(global.ShopUI.el("td", "", String(item.quantity)));
        tr.appendChild(
          global.ShopUI.el("td", "", global.ShopApi.formatPrice(item.price_cents, item.currency))
        );
        tr.appendChild(
          global.ShopUI.el(
            "td",
            "",
            global.ShopApi.formatPrice(item.line_total_cents, item.currency)
          )
        );
        tbody.appendChild(tr);
      });

      const currency = items[0] ? items[0].currency : "USD";
      totalEl.textContent = global.ShopApi.formatPrice(cart.total_cents, currency);
    }

    async function loadCheckoutCart() {
      try {
        const res = await global.ShopApi.apiFetch("/api/cart");
        renderSummary(res.data);
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Failed to load cart");
      }
    }

    placeOrderBtn.addEventListener("click", async function () {
      if (!currentCart || !currentCart.items || currentCart.items.length === 0) {
        return;
      }
      placeOrderBtn.disabled = true;
      failedOrderLink.classList.add("hidden");
      newAttemptBtn.classList.add("hidden");
      global.ShopUI.showBanner(banner, "info", "Submitting order...");

      try {
        const payload = {
          items: currentCart.items.map(function (item) {
            return { product_id: item.product_id, quantity: item.quantity };
          }),
        };

        const res = await global.ShopApi.apiFetch("/api/orders", {
          method: "POST",
          headers: { "Idempotency-Key": currentIdempotencyKey },
          body: payload,
        });
        const order = res.data;

        if (order.status === "CONFIRMED") {
          clearAttemptKey();
          try {
            await global.ShopApi.apiFetch("/api/cart", { method: "DELETE" });
          } catch (_err) {
            // Best-effort cart clear after order confirmation
          }
          global.location.href = "/order.html?id=" + encodeURIComponent(order.id);
          return;
        }

        if (order.status === "PENDING") {
          clearAttemptKey();
          global.location.href =
            "/order.html?id=" + encodeURIComponent(order.id) + "&from_checkout=1";
          return;
        }

        // FAILED: preserve cart and display failure reason
        const reason = order.failure_reason || "Order failed during checkout.";
        global.ShopUI.showBanner(
          banner,
          "error",
          "Order failed: " + reason + " (Your cart was preserved.)"
        );
        failedOrderLink.href = "/order.html?id=" + encodeURIComponent(order.id);
        failedOrderLink.classList.remove("hidden");
        newAttemptBtn.classList.remove("hidden");
        placeOrderBtn.textContent = "Retry Checkout";
      } catch (err) {
        // Network/5xx error: keep the exact same Idempotency-Key for safe retry
        global.ShopUI.showBanner(
          banner,
          "error",
          (err.message || "Checkout request failed") +
            " — click Retry Checkout to safely retry with the same Idempotency-Key."
        );
        placeOrderBtn.textContent = "Retry Checkout";
      } finally {
        placeOrderBtn.disabled = false;
      }
    });

    newAttemptBtn.addEventListener("click", function () {
      if (!currentCart || !currentCart.items) {
        return;
      }
      const sig = computeCartSignature(currentCart.items);
      currentIdempotencyKey = getOrCreateAttemptKey(sig, true);
      keyDisplay.textContent = currentIdempotencyKey;
      newAttemptBtn.classList.add("hidden");
      failedOrderLink.classList.add("hidden");
      placeOrderBtn.textContent = "Place Order";
      global.ShopUI.showBanner(
        banner,
        "info",
        "Generated a new Idempotency-Key for a fresh checkout attempt."
      );
    });

    loadCheckoutCart();
  });
})(window);
