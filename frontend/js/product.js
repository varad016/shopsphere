(function (global) {
  "use strict";

  document.addEventListener("DOMContentLoaded", async function () {
    global.ShopUI.renderHeader("products");

    const banner = document.getElementById("product-banner");
    const detailContainer = document.getElementById("product-detail");
    const params = new URLSearchParams(global.location.search);
    const productId = params.get("id");

    if (!productId) {
      global.ShopUI.showBanner(banner, "error", "Missing product ID.");
      return;
    }

    try {
      const res = await global.ShopApi.apiFetch(
        "/api/products/" + encodeURIComponent(productId)
      );
      const product = res.data;

      const layout = global.ShopUI.el("div", "detail-layout");

      const imgWrap = global.ShopUI.el("div", "detail-img-wrap");
      const img = document.createElement("img");
      img.src = global.ShopApi.safeImageUrl(product.image_url);
      img.alt = String(product.name || "Product");
      imgWrap.appendChild(img);

      const info = global.ShopUI.el("div");
      info.appendChild(
        global.ShopUI.el(
          "div",
          "product-meta",
          (product.category || "General") + " • SKU " + (product.sku || "")
        )
      );
      info.appendChild(global.ShopUI.el("h1", "", product.name));
      info.appendChild(
        global.ShopUI.el(
          "div",
          "product-price",
          global.ShopApi.formatPrice(product.price_cents, product.currency)
        )
      );
      info.appendChild(global.ShopUI.el("p", "", product.description || "No description provided."));

      const addForm = global.ShopUI.el("form", "product-actions");
      const qtyLabel = global.ShopUI.el("label", "", "Qty:");
      qtyLabel.htmlFor = "detail-qty";
      const qtyInput = global.ShopUI.el("input", "input");
      qtyInput.id = "detail-qty";
      qtyInput.type = "number";
      qtyInput.min = "1";
      qtyInput.max = "99";
      qtyInput.value = "1";

      const addBtn = global.ShopUI.el("button", "btn", "Add to Cart");
      addBtn.type = "submit";

      addForm.addEventListener("submit", async function (event) {
        event.preventDefault();
        if (!global.ShopApi.getToken()) {
          const next = encodeURIComponent(global.location.pathname + global.location.search);
          global.location.href = "/login.html?next=" + next;
          return;
        }
        const qty = Number.parseInt(qtyInput.value, 10);
        if (!Number.isInteger(qty) || qty < 1) {
          global.ShopUI.showBanner(banner, "error", "Quantity must be at least 1.");
          return;
        }
        addBtn.disabled = true;
        try {
          await global.ShopApi.apiFetch("/api/cart/items", {
            method: "POST",
            body: { product_id: product.id, quantity: qty },
          });
          await global.ShopUI.refreshCartCount();
          global.ShopUI.showBanner(
            banner,
            "success",
            "Added " + qty + " x \"" + product.name + "\" to cart."
          );
        } catch (err) {
          global.ShopUI.showBanner(banner, "error", err.message || "Failed to add to cart");
        } finally {
          addBtn.disabled = false;
        }
      });

      addForm.appendChild(qtyLabel);
      addForm.appendChild(qtyInput);
      addForm.appendChild(addBtn);
      info.appendChild(addForm);

      layout.appendChild(imgWrap);
      layout.appendChild(info);
      detailContainer.replaceChildren(layout);
      detailContainer.classList.remove("hidden");
    } catch (err) {
      global.ShopUI.showBanner(banner, "error", err.message || "Product not found");
    }
  });
})(window);
