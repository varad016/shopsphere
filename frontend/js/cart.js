(function (global) {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    global.ShopUI.renderHeader("cart");
    if (!global.ShopUI.requireAuthOrRedirect()) {
      return;
    }

    const banner = document.getElementById("cart-banner");
    const emptyBox = document.getElementById("cart-empty");
    const contentBox = document.getElementById("cart-content");
    const tbody = document.getElementById("cart-tbody");
    const totalEl = document.getElementById("cart-total");
    const ttlEl = document.getElementById("cart-ttl");
    const clearBtn = document.getElementById("clear-cart-btn");

    function renderCart(cart) {
      const items = (cart && cart.items) || [];
      if (items.length === 0) {
        contentBox.classList.add("hidden");
        emptyBox.classList.remove("hidden");
        ttlEl.textContent = "";
        global.ShopUI.refreshCartCount();
        return;
      }

      emptyBox.classList.add("hidden");
      contentBox.classList.remove("hidden");
      ttlEl.textContent = cart.ttl_seconds ? "Expires in " + cart.ttl_seconds + "s" : "";

      tbody.replaceChildren();
      items.forEach(function (item) {
        const tr = document.createElement("tr");

        const tdName = document.createElement("td");
        const link = global.ShopUI.el("a", "", item.name);
        link.href = "/product.html?id=" + encodeURIComponent(item.product_id);
        tdName.appendChild(link);

        const tdPrice = global.ShopUI.el(
          "td",
          "",
          global.ShopApi.formatPrice(item.price_cents, item.currency)
        );

        const tdQty = document.createElement("td");
        const qtyWrap = global.ShopUI.el("div", "product-actions");
        const qtyInput = global.ShopUI.el("input", "input");
        qtyInput.type = "number";
        qtyInput.min = "0";
        qtyInput.max = "999";
        qtyInput.value = String(item.quantity);

        const updBtn = global.ShopUI.el("button", "btn btn-secondary btn-sm", "Update");
        updBtn.type = "button";
        updBtn.addEventListener("click", async function () {
          const nextQty = Number.parseInt(qtyInput.value, 10);
          if (!Number.isInteger(nextQty) || nextQty < 0) {
            global.ShopUI.showBanner(banner, "error", "Quantity must be 0 or more.");
            return;
          }
          updBtn.disabled = true;
          try {
            const res = await global.ShopApi.apiFetch(
              "/api/cart/items/" + encodeURIComponent(item.product_id),
              { method: "PUT", body: { quantity: nextQty } }
            );
            renderCart(res.data);
            global.ShopUI.showBanner(banner, "success", "Cart updated.");
          } catch (err) {
            global.ShopUI.showBanner(banner, "error", err.message || "Update failed");
          } finally {
            updBtn.disabled = false;
          }
        });
        qtyWrap.appendChild(qtyInput);
        qtyWrap.appendChild(updBtn);
        tdQty.appendChild(qtyWrap);

        const tdLineTotal = global.ShopUI.el(
          "td",
          "",
          global.ShopApi.formatPrice(item.line_total_cents, item.currency)
        );

        const tdAction = document.createElement("td");
        const remBtn = global.ShopUI.el("button", "btn btn-danger btn-sm", "Remove");
        remBtn.type = "button";
        remBtn.addEventListener("click", async function () {
          remBtn.disabled = true;
          try {
            const res = await global.ShopApi.apiFetch(
              "/api/cart/items/" + encodeURIComponent(item.product_id),
              { method: "DELETE" }
            );
            renderCart(res.data);
          } catch (err) {
            global.ShopUI.showBanner(banner, "error", err.message || "Remove failed");
          } finally {
            remBtn.disabled = false;
          }
        });
        tdAction.appendChild(remBtn);

        tr.appendChild(tdName);
        tr.appendChild(tdPrice);
        tr.appendChild(tdQty);
        tr.appendChild(tdLineTotal);
        tr.appendChild(tdAction);
        tbody.appendChild(tr);
      });

      const currency = items[0] ? items[0].currency : "USD";
      totalEl.textContent = global.ShopApi.formatPrice(cart.total_cents, currency);
      global.ShopUI.refreshCartCount();
    }

    async function loadCart() {
      try {
        const res = await global.ShopApi.apiFetch("/api/cart");
        renderCart(res.data);
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Failed to load cart");
      }
    }

    clearBtn.addEventListener("click", async function () {
      clearBtn.disabled = true;
      try {
        await global.ShopApi.apiFetch("/api/cart", { method: "DELETE" });
        renderCart({ items: [], total_cents: 0, ttl_seconds: 0 });
        global.ShopUI.showBanner(banner, "info", "Cart cleared.");
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Failed to clear cart");
      } finally {
        clearBtn.disabled = false;
      }
    });

    loadCart();
  });
})(window);
