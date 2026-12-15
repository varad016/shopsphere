(function (global) {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    global.ShopUI.renderHeader("orders");
    if (!global.ShopUI.requireAuthOrRedirect()) {
      return;
    }

    const POLL_INTERVAL_MS = 1500;
    const banner = document.getElementById("order-banner");
    const card = document.getElementById("order-card");
    const orderIdEl = document.getElementById("order-id");
    const statusBadgeWrap = document.getElementById("order-status-badge");
    const paymentEl = document.getElementById("order-payment-status");
    const stockEl = document.getElementById("order-stock-status");
    const createdEl = document.getElementById("order-created-at");
    const failureBox = document.getElementById("order-failure-box");
    const tbody = document.getElementById("order-items-tbody");
    const totalEl = document.getElementById("order-total");

    const params = new URLSearchParams(global.location.search);
    const orderId = params.get("id");
    const fromCheckout = params.get("from_checkout") === "1";

    let pollTimer = null;
    let cartClearedForConfirmed = false;

    if (!orderId) {
      global.ShopUI.showBanner(banner, "error", "Missing order ID.");
      return;
    }

    function renderOrder(order) {
      card.classList.remove("hidden");
      orderIdEl.textContent = order.id;
      statusBadgeWrap.replaceChildren(global.ShopUI.statusBadge(order.status));
      paymentEl.textContent = order.payment_status || "-";
      stockEl.textContent = order.stock_status || "-";
      createdEl.textContent = global.ShopApi.formatDate(order.created_at);

      if (order.status === "FAILED") {
        failureBox.textContent =
          "Failure reason: " + (order.failure_reason || "Unknown error");
        failureBox.classList.remove("hidden");
      } else {
        failureBox.textContent = "";
        failureBox.classList.add("hidden");
      }

      tbody.replaceChildren();
      (order.items || []).forEach(function (item) {
        const tr = document.createElement("tr");
        const tdName = document.createElement("td");
        const link = global.ShopUI.el("a", "", item.product_name);
        link.href = "/product.html?id=" + encodeURIComponent(item.product_id);
        tdName.appendChild(link);

        tr.appendChild(tdName);
        tr.appendChild(global.ShopUI.el("td", "", String(item.quantity)));
        tr.appendChild(
          global.ShopUI.el(
            "td",
            "",
            global.ShopApi.formatPrice(item.unit_price_cents, order.currency)
          )
        );
        tr.appendChild(
          global.ShopUI.el(
            "td",
            "",
            global.ShopApi.formatPrice(item.line_total_cents, order.currency)
          )
        );
        tbody.appendChild(tr);
      });

      totalEl.textContent = global.ShopApi.formatPrice(
        order.total_amount_cents,
        order.currency
      );
    }

    async function fetchAndUpdate() {
      try {
        const res = await global.ShopApi.apiFetch(
          "/api/orders/" + encodeURIComponent(orderId)
        );
        const order = res.data;
        renderOrder(order);

        if (order.status === "PENDING") {
          global.ShopUI.showBanner(
            banner,
            "warning",
            "Order is currently PENDING. Polling for updates..."
          );
          pollTimer = global.setTimeout(fetchAndUpdate, POLL_INTERVAL_MS);
          return;
        }

        if (order.status === "CONFIRMED") {
          if (fromCheckout && !cartClearedForConfirmed) {
            cartClearedForConfirmed = true;
            try {
              await global.ShopApi.apiFetch("/api/cart", { method: "DELETE" });
              await global.ShopUI.refreshCartCount();
            } catch (_err) {
              // ignore best-effort cart clear
            }
          }
          global.ShopUI.showBanner(banner, "success", "Order confirmed!");
          return;
        }

        global.ShopUI.showBanner(
          banner,
          "error",
          "Order failed: " + (order.failure_reason || "Checkout failed")
        );
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Failed to load order");
      }
    }

    global.addEventListener("beforeunload", function () {
      if (pollTimer) {
        global.clearTimeout(pollTimer);
      }
    });

    fetchAndUpdate();
  });
})(window);
