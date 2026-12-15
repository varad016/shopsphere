(function (global) {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    global.ShopUI.renderHeader("orders");
    if (!global.ShopUI.requireAuthOrRedirect()) {
      return;
    }

    const PAGE_SIZE = 15;
    let offset = 0;

    const banner = document.getElementById("orders-banner");
    const totalLabel = document.getElementById("orders-total");
    const emptyBox = document.getElementById("orders-empty");
    const card = document.getElementById("orders-card");
    const tbody = document.getElementById("orders-tbody");
    const pageLabel = document.getElementById("orders-page");
    const prevBtn = document.getElementById("orders-prev");
    const nextBtn = document.getElementById("orders-next");

    async function loadOrders() {
      try {
        const res = await global.ShopApi.apiFetch(
          "/api/orders?limit=" + PAGE_SIZE + "&offset=" + offset
        );
        const data = res.data || { items: [], total: 0 };
        const items = data.items || [];
        const total = Number(data.total || 0);

        totalLabel.textContent = total + " order" + (total === 1 ? "" : "s");

        if (total === 0) {
          card.classList.add("hidden");
          emptyBox.classList.remove("hidden");
          return;
        }

        emptyBox.classList.add("hidden");
        card.classList.remove("hidden");
        tbody.replaceChildren();

        items.forEach(function (order) {
          const tr = document.createElement("tr");

          const tdId = document.createElement("td");
          const link = global.ShopUI.el("a", "mono", order.id);
          link.href = "/order.html?id=" + encodeURIComponent(order.id);
          tdId.appendChild(link);

          const tdCreated = global.ShopUI.el(
            "td",
            "",
            global.ShopApi.formatDate(order.created_at)
          );

          const tdStatus = document.createElement("td");
          tdStatus.appendChild(global.ShopUI.statusBadge(order.status));

          const tdTotal = global.ShopUI.el(
            "td",
            "",
            global.ShopApi.formatPrice(order.total_amount_cents, order.currency)
          );

          const tdNotes = global.ShopUI.el(
            "td",
            "",
            order.failure_reason ? order.failure_reason : "-"
          );

          tr.appendChild(tdId);
          tr.appendChild(tdCreated);
          tr.appendChild(tdStatus);
          tr.appendChild(tdTotal);
          tr.appendChild(tdNotes);
          tbody.appendChild(tr);
        });

        const currentPage = Math.floor(offset / PAGE_SIZE) + 1;
        const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
        pageLabel.textContent = "Page " + currentPage + " of " + totalPages;
        prevBtn.disabled = offset <= 0;
        nextBtn.disabled = offset + PAGE_SIZE >= total;
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Failed to load orders");
      }
    }

    prevBtn.addEventListener("click", function () {
      if (offset >= PAGE_SIZE) {
        offset -= PAGE_SIZE;
        loadOrders();
      }
    });

    nextBtn.addEventListener("click", function () {
      offset += PAGE_SIZE;
      loadOrders();
    });

    loadOrders();
  });
})(window);
