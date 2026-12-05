(function () {
  "use strict";

  const VIEW_META = {
    chat: ["Chat", "Conversational AI, RAG & Quick Actions"],
    memory: ["Memory", "Long-Term Facts, Preferences & Saved Sessions"],
    documents: ["Documents (RAG)", "Drag-and-Drop Ingestion & Local Vector Search"],
    tools: ["Tools", "Sandboxed Tool Execution & Single-Use Token Approvals"],
    planner: ["Planner", "Multi-Step Task Planning & Controlled Execution"],
    status: ["System Status", "Live Ollama, Connectivity, Hardware & KB Telemetry"],
    settings: ["Settings", "General, Model, Web & Persistent Storage Controls"],
    about: ["About", "OfflineMind Architecture, Scope & Security Guarantees"],
  };

  let activeView = "chat";
  const viewHooks = new Map();

  function registerHook(viewKey, fn) {
    viewHooks.set(viewKey, fn);
  }

  function showView(viewKey) {
    if (!VIEW_META[viewKey]) return;
    activeView = viewKey;

    document.querySelectorAll(".view-panel").forEach((el) => {
      el.classList.toggle("active", el.id === `view-${viewKey}`);
    });
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewKey);
    });

    const [title, subtitle] = VIEW_META[viewKey];
    const titleEl = document.getElementById("topbar-title");
    const subEl = document.getElementById("topbar-subtitle");
    if (titleEl) titleEl.textContent = title;
    if (subEl) subEl.textContent = subtitle;

    const hook = viewHooks.get(viewKey);
    if (typeof hook === "function") hook();
  }

  function initNavigation() {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        showView(btn.dataset.view);
      });
    });
  }

  window.NebulaNav = {
    initNavigation,
    showView,
    registerHook,
    getActiveView: () => activeView,
  };
})();
