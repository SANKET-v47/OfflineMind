(function () {
  "use strict";

  const { escapeHtml, showToast, openModal, closeModal } = window.NebulaUI;

  async function refreshStatus() {
    const grid = document.getElementById("status-cards-grid");
    const raw = document.getElementById("status-raw-console");
    if (raw) raw.textContent = "Refreshing system telemetry...";

    const res = await window.NebulaAPI.call("get_system_status");
    if (!res.ok) {
      if (raw) raw.textContent = `Telemetry refresh failed: ${res.error}`;
      return;
    }

    const ol = res.ollama || {};
    const net = res.network || {};
    const kb = res.knowledge || {};
    const tel = res.telemetry || {};
    const tm = res.time || {};

    const cards = [
      {
        label: "🔌 Ollama Connection",
        badge: ol.available ? ["Connected", "ok"] : ["Unavailable", "err"],
        value: ol.available ? "Reachable at localhost:11434" : "Not reachable (Fallback active)",
      },
      {
        label: "🤖 Active Model",
        badge: [ol.available ? "Active" : "Configured", "purple"],
        value: ol.configured_model || "llama3.2:3b",
      },
      {
        label: "📦 Installed Models",
        badge: [`${(ol.installed_models || []).length} Found`, (ol.installed_models || []).length ? "ok" : "warn"],
        value: (ol.installed_models || []).join(", ") || "None detected",
      },
      {
        label: "🧠 Memory Storage",
        badge: [kb.memory_enabled ? "Enabled" : "Paused", kb.memory_enabled ? "ok" : "warn"],
        value: `${kb.long_term_memories || 0} facts • ${kb.saved_sessions || 0} saved sessions`,
      },
      {
        label: "📄 Document Index (RAG)",
        badge: [kb.indexed_docs ? "Indexed" : "Empty", "purple"],
        value: `${kb.indexed_docs || 0} documents • ${kb.total_chunks || 0} chunks`,
      },
      {
        label: "🌐 Web & Connectivity",
        badge: [net.simulated_offline ? "SIM OFFLINE" : net.online ? "ONLINE" : "OFFLINE", net.simulated_offline || !net.online ? "err" : "ok"],
        value: `Web Search: ${net.web_search_enabled ? "ON" : "OFF"} • Network: ${net.online ? "Online" : "Offline"}`,
      },
      {
        label: "🛡️ Application Health",
        badge: [kb.strict_tokens ? "Healthy" : "Warning", kb.strict_tokens ? "ok" : "warn"],
        value: `Disk: ${tel.disk_free_gb ?? "?"}/${tel.disk_total_gb ?? "?"} GB free • strict_tokens=${kb.strict_tokens}`,
      },
    ];

    if (grid) {
      grid.innerHTML = cards
        .map(
          (c) => `
        <div class="telemetry-card">
          <div class="telemetry-card-head">
            <span>${escapeHtml(c.label)}</span>
            <span class="pill ${c.badge[1]}">${escapeHtml(c.badge[0])}</span>
          </div>
          <div class="telemetry-card-val">${escapeHtml(c.value)}</div>
        </div>`
        )
        .join("");
    }

    if (raw) {
      const lines = [
        "=== SYSTEM TELEMETRY ===",
        ...Object.entries(tel).map(([k, v]) => `  ${k}: ${v}`),
        `  local_time: ${tm.local_time || "?"} (${tm.weekday || "?"})`,
        "",
        "=== KNOWLEDGE & SECURITY ===",
        `  verified_facts: ${kb.verified_facts}`,
        `  pending_conflicts: ${kb.pending_conflicts}`,
        `  strict_tokens: ${kb.strict_tokens}`,
      ];
      raw.textContent = lines.join("\n");
    }
  }

  async function showHistoryModal() {
    const res = await window.NebulaAPI.call("get_fact_history");
    const rows = res.history || [];
    const body = rows.length
      ? rows
          .map(
            (r) =>
              `<div class="rag-hit"><strong>${escapeHtml(r.entity)}.${escapeHtml(r.attribute)}</strong> (v${Number(r.version)}) • ${escapeHtml(String(r.timestamp).slice(0, 19))}<br/>${escapeHtml(r.old_value)} → <strong>${escapeHtml(r.new_value)}</strong> (${escapeHtml(r.source)})</div>`
          )
          .join("")
      : '<div class="empty-state">No fact audit history recorded yet.</div>';

    const dlg = openModal(`
      <div class="modal-header"><h3>📜 Fact Audit History</h3><button id="h-close" class="btn" type="button">✕</button></div>
      <div style="display:flex;flex-direction:column;gap:8px;max-height:58vh;overflow-y:auto;">${body}</div>
    `);
    dlg?.querySelector("#h-close")?.addEventListener("click", closeModal);
  }

  async function showConflictsModal() {
    const res = await window.NebulaAPI.call("get_review_queue");
    const items = res.items || [];
    const body = items.length
      ? items
          .map(
            (it) => `
          <div class="rag-hit" data-id="${Number(it.id)}">
            <div><strong>#${Number(it.id)} ${escapeHtml(it.entity)}.${escapeHtml(it.attribute)}</strong></div>
            <div>Current: ${escapeHtml(it.current_value || "(None)")} | Incoming: <strong>${escapeHtml(it.incoming_value)}</strong></div>
            <div style="color:var(--text-secondary);font-size:11.5px;margin:4px 0;">${escapeHtml(it.reason)}</div>
            <div class="toolbar-row">
              <button class="btn btn-success btn-c-accept" data-id="${Number(it.id)}" type="button">✓ Accept</button>
              <button class="btn btn-danger btn-c-reject" data-id="${Number(it.id)}" type="button">✕ Reject</button>
            </div>
          </div>`
          )
          .join("")
      : '<div class="empty-state">✓ No pending knowledge conflicts in review queue.</div>';

    const dlg = openModal(`
      <div class="modal-header"><h3>⚖️ Conflict Review Queue</h3><button id="cq-close" class="btn" type="button">✕</button></div>
      <div id="cq-list" style="display:flex;flex-direction:column;gap:8px;max-height:58vh;overflow-y:auto;">${body}</div>
    `);
    if (!dlg) return;
    dlg.querySelector("#cq-close")?.addEventListener("click", closeModal);
    dlg.querySelectorAll(".btn-c-accept").forEach((b) =>
      b.addEventListener("click", async () => {
        const r = await window.NebulaAPI.call("resolve_review", Number(b.dataset.id), true);
        showToast(r.message || "Conflict accepted.", "ok");
        closeModal();
        refreshStatus();
      })
    );
    dlg.querySelectorAll(".btn-c-reject").forEach((b) =>
      b.addEventListener("click", async () => {
        const r = await window.NebulaAPI.call("resolve_review", Number(b.dataset.id), false);
        showToast(r.message || "Conflict rejected.", "warn");
        closeModal();
        refreshStatus();
      })
    );
  }

  function initStatus() {
    document.getElementById("btn-status-refresh")?.addEventListener("click", refreshStatus);
    document.getElementById("btn-status-sync")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("sync_sources");
      if (!res.ok) showToast(res.error || res.message || "Sync failed.", "warn");
      else showToast(res.message || "Sync completed.", "ok");
      refreshStatus();
    });
    document.getElementById("btn-status-history")?.addEventListener("click", showHistoryModal);
    document.getElementById("btn-status-conflicts")?.addEventListener("click", showConflictsModal);

    window.NebulaNav.registerHook("status", refreshStatus);
  }

  window.NebulaStatus = { initStatus, refreshStatus, showConflictsModal };
})();
