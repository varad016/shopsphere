(function (global) {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    global.ShopUI.renderHeader("products");

    const PAGE_SIZE = 12;
    let offset = 0;

    const banner = document.getElementById("products-banner");
    const grid = document.getElementById("products-grid");
    const countLabel = document.getElementById("products-count");
    const pageIndicator = document.getElementById("page-indicator");
    const filtersForm = document.getElementById("filters-form");
    const searchInput = document.getElementById("search-input");
    const categorySelect = document.getElementById("category-select");
    const prevBtn = document.getElementById("prev-page");
    const nextBtn = document.getElementById("next-page");

    function renderProductCard(product) {
      const card = global.ShopUI.el("article", "card product-card");

      const top = global.ShopUI.el("div");
      const imgWrap = global.ShopUI.el("a", "product-img-wrap");
      imgWrap.href = "/product.html?id=" + encodeURIComponent(product.id);
      const img = document.createElement("img");
      img.src = global.ShopApi.safeImageUrl(product.image_url);
      img.alt = String(product.name || "Product");
      imgWrap.appendChild(img);

      const meta = global.ShopUI.el(
        "div",
        "product-meta",
        (product.category || "General") + " • " + (product.sku || "")
      );
      const title = global.ShopUI.el("h2", "product-title");
      const titleLink = global.ShopUI.el("a", "", product.name);
      titleLink.href = "/product.html?id=" + encodeURIComponent(product.id);
      title.appendChild(titleLink);

      const price = global.ShopUI.el(
        "div",
        "product-price",
        global.ShopApi.formatPrice(product.price_cents, product.currency)
      );

      top.appendChild(imgWrap);
      top.appendChild(meta);
      top.appendChild(title);
      top.appendChild(price);

      const actions = global.ShopUI.el("div", "product-actions");
      const detailBtn = global.ShopUI.el("a", "btn btn-secondary btn-sm", "Details");
      detailBtn.href = "/product.html?id=" + encodeURIComponent(product.id);

      const addBtn = global.ShopUI.el("button", "btn btn-sm", "Add to Cart");
      addBtn.type = "button";
      addBtn.addEventListener("click", async function () {
        if (!global.ShopApi.getToken()) {
          global.location.href = "/login.html?next=" + encodeURIComponent("/");
          return;
        }
        addBtn.disabled = true;
        try {
          await global.ShopApi.apiFetch("/api/cart/items", {
            method: "POST",
            body: { product_id: product.id, quantity: 1 },
          });
          await global.ShopUI.refreshCartCount();
          global.ShopUI.showBanner(
            banner,
            "success",
            "Added \"" + product.name + "\" to cart."
          );
        } catch (err) {
          global.ShopUI.showBanner(banner, "error", err.message || "Could not add to cart");
        } finally {
          addBtn.disabled = false;
        }
      });

      actions.appendChild(detailBtn);
      actions.appendChild(addBtn);

      card.appendChild(top);
      card.appendChild(actions);
      return card;
    }

    async function loadProducts() {
      global.ShopUI.showBanner(banner, "info", "");
      const params = new URLSearchParams();
      params.set("limit", String(PAGE_SIZE));
      params.set("offset", String(offset));
      if (categorySelect.value) {
        params.set("category", categorySelect.value);
      }
      if (searchInput.value.trim()) {
        params.set("search", searchInput.value.trim());
      }

      try {
        const res = await global.ShopApi.apiFetch("/api/products?" + params.toString());
        const payload = res.data || { items: [], total: 0 };
        const items = payload.items || [];
        const total = Number(payload.total || 0);

        countLabel.textContent = total + " item" + (total === 1 ? "" : "s");
        grid.replaceChildren();

        if (items.length === 0) {
          grid.appendChild(global.ShopUI.el("p", "muted", "No products matched your filters."));
        } else {
          items.forEach(function (item) {
            grid.appendChild(renderProductCard(item));
          });
        }

        const currentPage = Math.floor(offset / PAGE_SIZE) + 1;
        const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
        pageIndicator.textContent = "Page " + currentPage + " of " + totalPages;
        prevBtn.disabled = offset <= 0;
        nextBtn.disabled = offset + PAGE_SIZE >= total;
      } catch (err) {
        grid.replaceChildren();
        global.ShopUI.showBanner(banner, "error", err.message || "Failed to load products");
      }
    }

    filtersForm.addEventListener("submit", function (event) {
      event.preventDefault();
      offset = 0;
      loadProducts();
    });

    prevBtn.addEventListener("click", function () {
      if (offset >= PAGE_SIZE) {
        offset -= PAGE_SIZE;
        loadProducts();
      }
    });

    nextBtn.addEventListener("click", function () {
      offset += PAGE_SIZE;
      loadProducts();
    });

    loadProducts();
  });
})(window);
