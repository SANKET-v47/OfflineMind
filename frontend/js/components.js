(function () {
  "use strict";

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, type = "ok", timeoutMs = 3600) {
    const stack = document.getElementById("toast-stack");
    if (!stack || !message) return;
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = String(message);
    stack.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, timeoutMs);
  }

  function setActivity(text) {
    const el = document.getElementById("footer-activity");
    if (el) el.textContent = String(text || "");
  }

  function openModal(htmlContent) {
    const backdrop = document.getElementById("modal-backdrop");
    const dialog = document.getElementById("modal-dialog");
    if (!backdrop || !dialog) return null;
    dialog.innerHTML = htmlContent;
    backdrop.classList.remove("hidden");
    return dialog;
  }

  function closeModal() {
    const backdrop = document.getElementById("modal-backdrop");
    const dialog = document.getElementById("modal-dialog");
    if (backdrop) backdrop.classList.add("hidden");
    if (dialog) dialog.innerHTML = "";
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(String(text || ""));
      } else {
        const ta = document.createElement("textarea");
        ta.value = String(text || "");
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      showToast("Copied to clipboard.", "ok", 1800);
    } catch {
      showToast("Unable to access clipboard.", "warn");
    }
  }

  window.NebulaUI = {
    escapeHtml,
    showToast,
    setActivity,
    openModal,
    closeModal,
    copyText,
  };
})();
