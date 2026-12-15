(function (global) {
  "use strict";

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function showBanner(container, type, message) {
    if (!container) {
      return;
    }
    container.replaceChildren();
    if (!message) {
      container.className = "hidden";
      return;
    }
    container.className = "banner banner-" + type;
    container.textContent = String(message);
  }

  function statusBadge(statusValue) {
    const normalized = String(statusValue || "").toUpperCase();
    let cls = "badge ";
    if (normalized === "CONFIRMED") {
      cls += "badge-confirmed";
    } else if (normalized === "FAILED") {
      cls += "badge-failed";
    } else {
      cls += "badge-pending";
    }
    return el("span", cls, normalized || "UNKNOWN");
  }

  async function renderHeader(activePage) {
    const header = document.getElementById("site-header");
    if (!header) {
      return;
    }

    const navWrap = el("div", "nav-container");
    const brand = el("a", "brand", "ShopSphere");
    brand.href = "/";

    const links = el("nav", "nav-links");
    const navItems = [
      { key: "products", href: "/", label: "Products" },
      { key: "cart", href: "/cart.html", label: "Cart", id: "nav-cart-link" },
      { key: "orders", href: "/orders.html", label: "Orders" },
    ];

    navItems.forEach(function (item) {
      const link = el("a", item.key === activePage ? "active" : "", item.label);
      link.href = item.href;
      if (item.id) {
        link.id = item.id;
      }
      links.appendChild(link);
    });

    const user = global.ShopApi.getStoredUser();
    const token = global.ShopApi.getToken();

    if (token && user) {
      const userLabel = el("span", "nav-user", user.email || "Signed in");
      const logoutBtn = el("button", "btn btn-secondary btn-sm", "Sign Out");
      logoutBtn.type = "button";
      logoutBtn.addEventListener("click", function () {
        global.ShopApi.clearSession();
        global.location.href = "/login.html";
      });
      links.appendChild(userLabel);
      links.appendChild(logoutBtn);
    } else {
      const loginLink = el(
        "a",
        activePage === "login" ? "active" : "",
        "Sign In / Register"
      );
      loginLink.href = "/login.html";
      links.appendChild(loginLink);
    }

    navWrap.appendChild(brand);
    navWrap.appendChild(links);
    header.replaceChildren(navWrap);

    if (token) {
      await refreshCartCount();
    }
  }

  async function refreshCartCount() {
    const cartLink = document.getElementById("nav-cart-link");
    if (!cartLink || !global.ShopApi.getToken()) {
      return;
    }
    try {
      const res = await global.ShopApi.apiFetch("/api/cart");
      const items = (res.data && res.data.items) || [];
      const count = items.reduce(function (sum, item) {
        return sum + Number(item.quantity || 0);
      }, 0);
      cartLink.textContent = "Cart (" + count + ")";
    } catch (_err) {
      cartLink.textContent = "Cart";
    }
  }

  function requireAuthOrRedirect() {
    if (!global.ShopApi.getToken()) {
      const next = encodeURIComponent(global.location.pathname + global.location.search);
      global.location.href = "/login.html?next=" + next;
      return false;
    }
    return true;
  }

  global.ShopUI = {
    el: el,
    showBanner: showBanner,
    statusBadge: statusBadge,
    renderHeader: renderHeader,
    refreshCartCount: refreshCartCount,
    requireAuthOrRedirect: requireAuthOrRedirect,
  };
})(window);
