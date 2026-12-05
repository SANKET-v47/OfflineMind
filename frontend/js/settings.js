(function () {
  "use strict";

  const { escapeHtml, showToast, openModal, closeModal } = window.NebulaUI;

  function showSettingsTab(tabKey) {
    document.querySelectorAll(".settings-tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabKey));
    document.querySelectorAll(".settings-tab-panel").forEach((p) => p.classList.toggle("active", p.id === `settings-tab-${tabKey}`));
  }

  function populateModels(models, activeModel) {
    const sel = document.getElementById("settings-model-select");
    if (!sel) return;
    sel.innerHTML = "";
    for (const m of models || []) {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      if (m === activeModel) opt.selected = true;
      sel.appendChild(opt);
    }
  }

  async function refreshSettings() {
    const res = await window.NebulaAPI.call("get_settings");
    if (!res.ok) return;
    const s = res.settings || {};
    const webToggle = document.getElementById("toggle-web");
    const offToggle = document.getElementById("toggle-offline");
    const memToggle = document.getElementById("toggle-memory");
    if (webToggle) webToggle.checked = Boolean(s.web_search_enabled);
    if (offToggle) offToggle.checked = Boolean(s.simulated_offline);
    if (memToggle) memToggle.checked = Boolean(s.memory_enabled);

    populateModels(res.models || [], s.selected_model);
    const bList = document.getElementById("settings-backups-list");
    if (bList) {
      const backups = res.backups || [];
      bList.textContent = backups.length ? `Recent DB snapshots (${backups.length}): ${backups.slice(0, 3).join(", ")}` : "No DB snapshots created yet.";
    }
  }

  async function triggerBackup() {
    const res = await window.NebulaAPI.call("create_backup");
    if (!res.ok) showToast(res.error || "Backup failed.", "err");
    else {
      showToast(res.message || "Backup created.", "ok");
      refreshSettings();
    }
  }

  function openAddFactModal() {
    const dlg = openModal(`
      <div class="modal-header"><h3>➕ Add Verified Knowledge Fact</h3><button id="f-close" class="btn" type="button">✕</button></div>
      <div style="display:flex;flex-direction:column;gap:8px;">
        <input id="f-entity" class="input-field" type="text" placeholder="Entity (e.g. College, User)" />
        <input id="f-attr" class="input-field" type="text" placeholder="Attribute (e.g. name, location)" />
        <input id="f-val" class="input-field" type="text" placeholder="Value" />
        <input id="f-src" class="input-field" type="text" value="User Manual Entry" placeholder="Source" />
      </div>
      <div class="modal-actions">
        <button id="f-cancel" class="btn" type="button">Cancel</button>
        <button id="f-save" class="btn btn-primary" type="button">Save Fact</button>
      </div>
    `);
    if (!dlg) return;
    dlg.querySelector("#f-close")?.addEventListener("click", closeModal);
    dlg.querySelector("#f-cancel")?.addEventListener("click", closeModal);
    dlg.querySelector("#f-save")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call(
        "add_fact",
        dlg.querySelector("#f-entity").value,
        dlg.querySelector("#f-attr").value,
        dlg.querySelector("#f-val").value,
        dlg.querySelector("#f-src").value,
        "general"
      );
      if (!res.ok) {
        showToast(res.error || "Unable to save fact.", "err");
        return;
      }
      closeModal();
      showToast(res.message || "Fact saved.", "ok");
    });
  }

  function initSettings() {
    document.querySelectorAll(".settings-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => showSettingsTab(btn.dataset.tab));
    });

    document.getElementById("toggle-web")?.addEventListener("change", async (e) => {
      const res = await window.NebulaAPI.call("update_settings", { web_search_enabled: Boolean(e.target.checked) });
      if (res.ok) showToast(`Web Intelligence ${e.target.checked ? "enabled" : "disabled"}.`, "ok");
    });

    document.getElementById("toggle-offline")?.addEventListener("change", async (e) => {
      const res = await window.NebulaAPI.call("update_settings", { simulated_offline: Boolean(e.target.checked) });
      if (res.ok) showToast(`Simulated Offline ${e.target.checked ? "enabled" : "disabled"}.`, e.target.checked ? "warn" : "ok");
    });

    document.getElementById("toggle-memory")?.addEventListener("change", async (e) => {
      const res = await window.NebulaAPI.call("update_settings", { memory_enabled: Boolean(e.target.checked) });
      if (res.ok) showToast(`Local Memory Persistence ${e.target.checked ? "enabled" : "paused"}.`, "ok");
    });

    document.getElementById("btn-model-refresh")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("list_models");
      if (res.ok) {
        populateModels(res.models || [], res.active_model);
        showToast(res.available ? `Detected ${(res.models || []).length} Ollama model(s).` : "Ollama unavailable.", res.available ? "ok" : "warn");
      }
    });

    document.getElementById("btn-model-apply")?.addEventListener("click", async () => {
      const chosen = document.getElementById("settings-model-select")?.value || "";
      const res = await window.NebulaAPI.call("switch_model", chosen);
      if (!res.ok) showToast(res.error || "Model switch failed.", "err");
      else showToast(res.message || `Switched to ${chosen}.`, "ok");
    });

    document.getElementById("btn-settings-backup")?.addEventListener("click", triggerBackup);
    document.getElementById("btn-kb-backup")?.addEventListener("click", triggerBackup);
    document.getElementById("btn-kb-add-fact")?.addEventListener("click", openAddFactModal);
    document.getElementById("btn-kb-export-mem")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("export_memory", "");
      if (res.ok) showToast(res.message || "Memory exported.", "ok");
      else if (res.error) showToast(res.error, "err");
    });
    document.getElementById("btn-web-sync")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("sync_sources");
      if (!res.ok) showToast(res.error || res.message || "Sync failed.", "warn");
      else showToast(res.message || "Sync succeeded.", "ok");
    });
    document.getElementById("btn-web-conflicts")?.addEventListener("click", () => {
      window.NebulaStatus.showConflictsModal();
    });

    window.NebulaNav.registerHook("settings", refreshSettings);
  }

  window.NebulaSettings = { initSettings, refreshSettings, showSettingsTab };
})();
