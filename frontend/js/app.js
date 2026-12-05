(function () {
  "use strict";

  const { escapeHtml, showToast, openModal, closeModal } = window.NebulaUI;

  let currentStatusSnapshot = {
    web_search_enabled: true,
    simulated_offline: false,
  };

  function applyHeaderStatus(st) {
    if (!st) return;
    currentStatusSnapshot = { ...currentStatusSnapshot, ...st };

    const docsEl = document.getElementById("badge-docs");
    const modelEl = document.getElementById("badge-model");
    const ollamaEl = document.getElementById("badge-ollama");
    const webBtn = document.getElementById("btn-header-web");
    const offBtn = document.getElementById("btn-header-offline");
    const sidePill = document.getElementById("sidebar-mode-pill");
    const sideText = document.getElementById("sidebar-mode-text");

    if (docsEl) docsEl.textContent = `📄 ${Number(st.doc_count || 0)} Docs`;
    if (modelEl) modelEl.textContent = `⚡ ${st.active_model || "llama3.2:3b"}`;
    if (ollamaEl) {
      ollamaEl.className = `pill ${st.ollama_available ? "ok" : "warn"}`;
      ollamaEl.textContent = st.ollama_available ? "● Ollama: Connected" : "● Ollama: Offline";
    }

    if (webBtn) {
      if (st.web_search_enabled && st.network_online) {
        webBtn.className = "pill pill-btn ok";
        webBtn.textContent = "● Web: ON";
      } else if (st.web_search_enabled && !st.network_online) {
        webBtn.className = "pill pill-btn warn";
        webBtn.textContent = "● Web: OFFLINE";
      } else {
        webBtn.className = "pill pill-btn";
        webBtn.textContent = "● Web: OFF";
      }
    }

    if (offBtn) {
      if (st.simulated_offline) {
        offBtn.className = "pill pill-btn err";
        offBtn.textContent = "🌐 Go Online";
      } else {
        offBtn.className = "pill pill-btn";
        offBtn.textContent = "🔒 Force Offline";
      }
    }

    if (sidePill && sideText) {
      if (st.simulated_offline) {
        sidePill.className = "mode-pill offline-sim";
        sideText.textContent = "Simulated Offline";
      } else if (st.network_online) {
        sidePill.className = "mode-pill";
        sideText.textContent = "Online Mode Ready";
      } else {
        sidePill.className = "mode-pill";
        sideText.textContent = "Offline Mode Ready";
      }
    }

    // Keep Settings toggles synced if toggled from Header
    const webToggle = document.getElementById("toggle-web");
    const offToggle = document.getElementById("toggle-offline");
    const memToggle = document.getElementById("toggle-memory");
    if (webToggle && typeof st.web_search_enabled === "boolean") webToggle.checked = st.web_search_enabled;
    if (offToggle && typeof st.simulated_offline === "boolean") offToggle.checked = st.simulated_offline;
    if (memToggle && typeof st.memory_enabled === "boolean") memToggle.checked = st.memory_enabled;
  }

  function showGlobalToolConfirmationModal(data) {
    const dlg = openModal(`
      <div class="modal-header">
        <h3>🛡️ Tool Security Approval Required</h3>
        <span class="pill warn">Single-use token</span>
      </div>
      <div class="tool-request-preview">
        <div><strong>Proposed Action:</strong> ${escapeHtml(data.proposed_action)}</div>
        <div class="target-line">Target Resource: ${escapeHtml(data.target_resource)}</div>
      </div>
      <p style="margin:8px 0;font-size:13px;color:var(--text-primary);">${escapeHtml(data.prompt)}</p>
      <p style="margin:0;font-size:12px;color:var(--text-secondary);">${escapeHtml(data.why_required)}</p>
      <div class="modal-actions">
        <button id="tc-reject" class="btn btn-danger" type="button">✕ Reject</button>
        <button id="tc-approve" class="btn btn-success" type="button">✓ Approve</button>
      </div>
    `);
    if (!dlg) return;
    dlg.querySelector("#tc-reject")?.addEventListener("click", async () => {
      await window.NebulaAPI.call("resolve_confirmation", data.request_id, false);
      closeModal();
    });
    dlg.querySelector("#tc-approve")?.addEventListener("click", async () => {
      await window.NebulaAPI.call("resolve_confirmation", data.request_id, true);
      closeModal();
    });
  }

  async function bootstrap() {
    window.NebulaNav.initNavigation();
    window.NebulaMemory.initMemory();
    window.NebulaDocuments.initDocuments();
    window.NebulaTools.initTools();
    window.NebulaPlanner.initPlanner();
    window.NebulaStatus.initStatus();
    window.NebulaSettings.initSettings();
    window.NebulaAbout.initAbout();

    document.getElementById("btn-header-web")?.addEventListener("click", async () => {
      const nextVal = !Boolean(currentStatusSnapshot.web_search_enabled);
      const res = await window.NebulaAPI.call("update_settings", { web_search_enabled: nextVal });
      if (res.ok && res.header_status) applyHeaderStatus(res.header_status);
      showToast(`Web Search ${nextVal ? "ON" : "OFF"}.`, "ok", 1800);
    });

    document.getElementById("btn-header-offline")?.addEventListener("click", async () => {
      const nextVal = !Boolean(currentStatusSnapshot.simulated_offline);
      const res = await window.NebulaAPI.call("update_settings", { simulated_offline: nextVal });
      if (res.ok && res.header_status) applyHeaderStatus(res.header_status);
      showToast(nextVal ? "Simulated Offline active." : "Offline simulation disabled.", nextVal ? "warn" : "ok", 2000);
    });

    window.NebulaAPI.on("status_update", applyHeaderStatus);
    window.NebulaAPI.on("tool_confirmation_requested", showGlobalToolConfirmationModal);

    const [, ping] = await Promise.all([
      window.NebulaChat.initChat(),
      window.NebulaAPI.call("ping"),
    ]);
    if (ping.ok && ping.status) applyHeaderStatus(ping.status);
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
