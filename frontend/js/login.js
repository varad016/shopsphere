(function (global) {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    global.ShopUI.renderHeader("login");

    const tabLogin = document.getElementById("tab-login");
    const tabRegister = document.getElementById("tab-register");
    const loginForm = document.getElementById("login-form");
    const registerForm = document.getElementById("register-form");
    const banner = document.getElementById("auth-banner");
    const loginSubmit = document.getElementById("login-submit");
    const registerSubmit = document.getElementById("register-submit");

    function safeNextPath() {
      const params = new URLSearchParams(global.location.search);
      const next = params.get("next") || "/";
      if (next.startsWith("/") && !next.startsWith("//")) {
        return next;
      }
      return "/";
    }

    function switchMode(mode) {
      global.ShopUI.showBanner(banner, "info", "");
      if (mode === "register") {
        loginForm.classList.add("hidden");
        registerForm.classList.remove("hidden");
        tabLogin.className = "btn btn-secondary";
        tabRegister.className = "btn";
      } else {
        registerForm.classList.add("hidden");
        loginForm.classList.remove("hidden");
        tabLogin.className = "btn";
        tabRegister.className = "btn btn-secondary";
      }
    }

    tabLogin.addEventListener("click", function () {
      switchMode("login");
    });
    tabRegister.addEventListener("click", function () {
      switchMode("register");
    });

    loginForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      global.ShopUI.showBanner(banner, "info", "");
      loginSubmit.disabled = true;
      try {
        const email = document.getElementById("login-email").value.trim();
        const password = document.getElementById("login-password").value;
        const res = await global.ShopApi.apiFetch("/api/auth/login", {
          method: "POST",
          body: { email: email, password: password },
        });
        global.ShopApi.setSession(res.data.access_token, res.data.user);
        global.location.href = safeNextPath();
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Sign in failed");
      } finally {
        loginSubmit.disabled = false;
      }
    });

    registerForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      global.ShopUI.showBanner(banner, "info", "");
      const fullName = document.getElementById("register-name").value.trim();
      const email = document.getElementById("register-email").value.trim();
      const password = document.getElementById("register-password").value;

      const byteLen = new TextEncoder().encode(password).length;
      if (byteLen > 72) {
        global.ShopUI.showBanner(
          banner,
          "error",
          "Password must not exceed 72 UTF-8 bytes."
        );
        return;
      }

      registerSubmit.disabled = true;
      try {
        const res = await global.ShopApi.apiFetch("/api/auth/register", {
          method: "POST",
          body: {
            full_name: fullName,
            email: email,
            password: password,
          },
        });
        global.ShopApi.setSession(res.data.access_token, res.data.user);
        global.location.href = safeNextPath();
      } catch (err) {
        global.ShopUI.showBanner(banner, "error", err.message || "Registration failed");
      } finally {
        registerSubmit.disabled = false;
      }
    });
  });
})(window);
