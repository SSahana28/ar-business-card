/**
 * Shared client utilities: API requests, offline cache, 3D tilt, and toast notifications.
 */

window.ARCardApp = {
  toast(message, isError = false) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = message;
    el.style.borderColor = isError ? "var(--danger)" : "var(--accent)";
    el.classList.add("show");
    clearTimeout(window.__toastTimer);
    window.__toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
  },

  async api(url, options = {}) {
    const config = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    if (options.body instanceof FormData) {
      delete config.headers["Content-Type"];
    }
    const res = await fetch(url, config);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  },

  cacheCard(card) {
    if (!card || !card.card_id) return;
    try {
      const cache = JSON.parse(localStorage.getItem("ar_card_cache") || "{}");
      cache[card.card_id.toUpperCase()] = card;
      localStorage.setItem("ar_card_cache", JSON.stringify(cache));
    } catch {
      // Ignore storage quota errors
    }
  },

  getCachedCard(cardId) {
    try {
      const cache = JSON.parse(localStorage.getItem("ar_card_cache") || "{}");
      return cache[String(cardId).toUpperCase()] || null;
    } catch {
      return null;
    }
  },

  recordEvent(cardId, eventType, source = "direct") {
    if (!cardId) return;
    fetch(`/api/cards/${encodeURIComponent(cardId)}/events`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event_type: eventType, source }),
      keepalive: true,
    }).catch(() => {});
  },

  attachTilt(element) {
    if (!element) return;
    element.addEventListener("mousemove", (e) => {
      const rect = element.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width;
      const y = (e.clientY - rect.top) / rect.height;
      const rotY = (x - 0.5) * 14;
      const rotX = (0.5 - y) * 12;
      element.style.setProperty("--mx", `${Math.round(x * 100)}%`);
      element.style.setProperty("--my", `${Math.round(y * 100)}%`);
      element.style.transform = `rotateX(${rotX}deg) rotateY(${rotY}deg)`;
    });
    element.addEventListener("mouseleave", () => {
      element.style.transform = "rotateX(0deg) rotateY(0deg)";
    });
  },

  escapeHtml(str) {
    return String(str || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  },

  initials(name) {
    const parts = String(name || "AR").trim().split(/\s+/);
    return parts.slice(0, 2).map((p) => p[0]?.toUpperCase() || "").join("") || "AR";
  },

  downloadVCard(card, source = "direct") {
    if (!card) return;
    const esc = (v) => String(v || "").replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\n/g, "\\n");
    const lines = [
      "BEGIN:VCARD",
      "VERSION:3.0",
      `FN:${esc(card.name)}`,
      card.company ? `ORG:${esc(card.company)}` : "",
      card.designation ? `TITLE:${esc(card.designation)}` : "",
      card.phone ? `TEL;TYPE=CELL:${esc(card.phone)}` : "",
      card.email ? `EMAIL;TYPE=INTERNET:${esc(card.email)}` : "",
      card.website ? `URL:${esc(card.website)}` : "",
      card.location ? `ADR;TYPE=WORK:;;${esc(card.location)};;;;` : "",
      "END:VCARD",
    ].filter(Boolean);
    const blob = new Blob([lines.join("\r\n") + "\r\n"], { type: "text/vcard;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${String(card.name || card.card_id || "contact").replace(/[^A-Za-z0-9_-]+/g, "_")}.vcf`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    this.recordEvent(card.card_id, "click_vcard", source);
    this.toast("Contact card (.vcf) saved");
  },
};

document.addEventListener("DOMContentLoaded", () => {
  const navLogout = document.getElementById("nav-logout-btn");
  if (navLogout) {
    navLogout.addEventListener("click", async () => {
      await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
      window.location.href = "/";
    });
  }
});
