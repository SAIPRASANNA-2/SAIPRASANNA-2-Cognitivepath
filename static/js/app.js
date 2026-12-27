/* CognitivePath shared utilities */
window.CP = (function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.getAttribute("content")) return meta.getAttribute("content");
    const input = document.querySelector('input[name="csrf_token"]');
    return input ? input.value : "";
  }

  async function apiFetch(url, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    opts.headers = { ...(opts.headers || {}) };
    const method = (opts.method || "GET").toUpperCase();
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      opts.headers["X-CSRF-Token"] = getCsrfToken();
    }
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch(url, opts);
    } catch (err) {
      return {
        status: 0,
        ok: false,
        data: { ok: false, error: `Network error: unable to reach the server (${err && err.message ? err.message : "connection failed"}).` },
      };
    }
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = { ok: false, error: `Unexpected server response (${resp.status}).` };
    }
    if (!resp.ok && data.ok === undefined) {
      data.ok = false;
    }
    return { status: resp.status, ok: resp.ok && data.ok !== false, data };
  }

  function toast(message, type = "info") {
    let container = document.getElementById("toast-container");
    if (!container) {
      container = document.createElement("div");
      container.id = "toast-container";
      container.setAttribute("aria-live", "polite");
      document.body.appendChild(container);
    }
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(8px)";
      el.style.transition = "all 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, 3600);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDuration(seconds) {
    const s = Math.max(0, Math.round(Number(seconds) || 0));
    if (s < 60) return `${s} sec`;
    const mins = Math.floor(s / 60);
    const rem = s % 60;
    return rem ? `${mins} min ${rem} s` : `${mins} min`;
  }

  function sourceBadgeClass(source) {
    if (source === "Camera Landmark Identified") return "badge-teal";
    if (source === "GPS Detected") return "badge-navy";
    if (source === "Manually Selected") return "badge-amber";
    return "badge-danger";
  }

  function saveLastPosition(posObj) {
    try {
      localStorage.setItem("cp_last_position", JSON.stringify(posObj));
    } catch (_) {}
  }

  function loadLastPosition() {
    try {
      const raw = localStorage.getItem("cp_last_position");
      return raw ? JSON.parse(raw) : null;
    } catch (_) {
      return null;
    }
  }

  function clearLastPosition() {
    try {
      localStorage.removeItem("cp_last_position");
    } catch (_) {}
  }

  // Mobile nav toggle & logout handler
  document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("nav-toggle");
    const links = document.getElementById("nav-links");
    if (toggle && links) {
      toggle.addEventListener("click", () => {
        const isOpen = links.classList.toggle("open");
        toggle.setAttribute("aria-expanded", String(isOpen));
      });
    }

    const logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        const res = await apiFetch("/api/auth/logout", { method: "POST" });
        if (res.ok) {
          clearLastPosition();
          window.location.href = res.data.redirect || "/";
        }
      });
    }

    const contrastBtn = document.getElementById("contrast-toggle");
    if (contrastBtn) {
      if (localStorage.getItem("cp_high_contrast") === "1") {
        document.body.classList.add("high-contrast");
      }
      contrastBtn.addEventListener("click", () => {
        const active = document.body.classList.toggle("high-contrast");
        localStorage.setItem("cp_high_contrast", active ? "1" : "0");
      });
    }
  });

  return {
    apiFetch,
    toast,
    escapeHtml,
    formatDuration,
    sourceBadgeClass,
    saveLastPosition,
    loadLastPosition,
    clearLastPosition,
    getCsrfToken,
  };
})();
