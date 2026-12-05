(function () {
  "use strict";

  const { escapeHtml, showToast, openModal, closeModal } = window.NebulaUI;

  function renderMemoryList(res) {
    const container = document.getElementById("memory-cards-list");
    const feedback = document.getElementById("memory-feedback");
    const sessBadge = document.getElementById("memory-sessions-count");
    if (!container) return;

    if (!res.ok) {
      if (feedback) feedback.textContent = res.error || "Unable to load memories.";
      return;
    }

    if (sessBadge) sessBadge.textContent = `Saved Sessions: ${(res.sessions || []).length}`;
    if (feedback) {
      feedback.textContent = res.message || `Showing ${res.items.length} of ${res.total} saved memory entries.`;
    }

    if (!res.items.length) {
      container.innerHTML =
        '<div class="empty-state glass-card">No saved memories yet. Click <strong>＋ Add Memory</strong> or tell Chat "Remember that ...".</div>';
      return;
    }

    container.innerHTML = res.items
      .map(
        (item) => `
      <div class="memory-card" data-key="${escapeHtml(item.key)}">
        <div class="memory-card-body">
          <div class="memory-card-meta">
            <span class="pill purple">${escapeHtml(item.category)}</span>
            <span>Key: <strong>${escapeHtml(item.key)}</strong></span>
            <span>• ${escapeHtml(item.updated_at)}</span>
          </div>
          <div class="memory-card-value">${escapeHtml(item.value)}</div>
        </div>
        <div class="memory-card-actions">
          <button class="btn btn-mem-edit" type="button" data-key="${escapeHtml(item.key)}" data-val="${escapeHtml(item.value)}">✏️ Edit</button>
          <button class="btn btn-danger btn-mem-del" type="button" data-key="${escapeHtml(item.key)}">🗑️ Delete</button>
        </div>
      </div>`
      )
      .join("");

    container.querySelectorAll(".btn-mem-edit").forEach((btn) => {
      btn.addEventListener("click", () => openEditModal(btn.dataset.key, btn.dataset.val));
    });
    container.querySelectorAll(".btn-mem-del").forEach((btn) => {
      btn.addEventListener("click", () => confirmDeleteMemory(btn.dataset.key));
    });
  }

  async function refreshMemory(searchOverride) {
    const searchEl = document.getElementById("memory-search");
    const q = typeof searchOverride === "string" ? searchOverride : searchEl?.value || "";
    const res = await window.NebulaAPI.call("get_memories", q);
    renderMemoryList(res);
  }

  function openAddModal() {
    const dlg = openModal(`
      <div class="modal-header">
        <h3>＋ Add Long-Term Memory</h3>
        <button id="m-close" class="btn" type="button">✕</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:10px;">
        <label style="font-size:12px;color:var(--text-secondary);">Memory Key (e.g. user_name, favorite_language)</label>
        <input id="m-key" class="input-field" type="text" placeholder="favorite_language" />
        <label style="font-size:12px;color:var(--text-secondary);">Stored Value</label>
        <input id="m-val" class="input-field" type="text" placeholder="Python" />
      </div>
      <div class="modal-actions">
        <button id="m-cancel" class="btn" type="button">Cancel</button>
        <button id="m-save" class="btn btn-primary" type="button">Save Memory</button>
      </div>
    `);
    if (!dlg) return;
    dlg.querySelector("#m-close").addEventListener("click", closeModal);
    dlg.querySelector("#m-cancel").addEventListener("click", closeModal);
    dlg.querySelector("#m-save").addEventListener("click", async () => {
      const k = dlg.querySelector("#m-key").value;
      const v = dlg.querySelector("#m-val").value;
      const res = await window.NebulaAPI.call("create_memory", k, v);
      if (!res.ok) {
        showToast(res.error || "Unable to save memory.", "err");
        return;
      }
      closeModal();
      renderMemoryList(res);
      showToast(res.message || "Memory saved.", "ok");
    });
    dlg.querySelector("#m-key").focus();
  }

  function openEditModal(key, oldVal) {
    const dlg = openModal(`
      <div class="modal-header">
        <h3>✏️ Edit Memory: ${escapeHtml(key)}</h3>
        <button id="m-close" class="btn" type="button">✕</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:10px;">
        <label style="font-size:12px;color:var(--text-secondary);">Updated Value</label>
        <input id="m-val" class="input-field" type="text" value="${escapeHtml(oldVal)}" />
      </div>
      <div class="modal-actions">
        <button id="m-cancel" class="btn" type="button">Cancel</button>
        <button id="m-save" class="btn btn-primary" type="button">Update Memory</button>
      </div>
    `);
    if (!dlg) return;
    dlg.querySelector("#m-close").addEventListener("click", closeModal);
    dlg.querySelector("#m-cancel").addEventListener("click", closeModal);
    dlg.querySelector("#m-save").addEventListener("click", async () => {
      const v = dlg.querySelector("#m-val").value;
      const res = await window.NebulaAPI.call("update_memory", key, v);
      if (!res.ok) {
        showToast(res.error || "Update failed.", "err");
        return;
      }
      closeModal();
      renderMemoryList(res);
      showToast(res.message || "Memory updated.", "ok");
    });
    dlg.querySelector("#m-val").focus();
  }

  function confirmDeleteMemory(key) {
    const dlg = openModal(`
      <div class="modal-header">
        <h3>🗑️ Confirm Delete Memory</h3>
        <button id="m-close" class="btn" type="button">✕</button>
      </div>
      <p style="margin:0;color:var(--text-secondary);">Permanently remove memory key <strong>${escapeHtml(key)}</strong>?</p>
      <div class="modal-actions">
        <button id="m-cancel" class="btn" type="button">Cancel</button>
        <button id="m-del" class="btn btn-danger" type="button">Delete Memory</button>
      </div>
    `);
    if (!dlg) return;
    dlg.querySelector("#m-close").addEventListener("click", closeModal);
    dlg.querySelector("#m-cancel").addEventListener("click", closeModal);
    dlg.querySelector("#m-del").addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("delete_memory", key);
      closeModal();
      if (!res.ok) showToast(res.error || "Delete failed.", "err");
      else {
        renderMemoryList(res);
        showToast(res.message || "Memory removed.", "ok");
      }
    });
  }

  function initMemory() {
    document.getElementById("memory-search")?.addEventListener("input", () => refreshMemory());
    document.getElementById("btn-mem-add")?.addEventListener("click", openAddModal);
    document.getElementById("btn-mem-refresh")?.addEventListener("click", () => refreshMemory());
    document.getElementById("btn-mem-export")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("export_memory", "");
      if (res.ok) showToast(res.message || "Memory exported.", "ok");
      else if (res.error) showToast(res.error, "err");
    });
    document.getElementById("btn-mem-import")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("import_memory", "");
      if (res.ok) {
        renderMemoryList(res);
        showToast(res.message || "Memory imported.", "ok");
      } else if (res.error) showToast(res.error, "err");
    });
    document.getElementById("btn-mem-save-session")?.addEventListener("click", () => {
      const dlg = openModal(`
        <div class="modal-header"><h3>💾 Save Chat Session</h3><button id="s-close" class="btn" type="button">✕</button></div>
        <input id="s-title" class="input-field" type="text" placeholder="Enter session title..." />
        <div class="modal-actions">
          <button id="s-cancel" class="btn" type="button">Cancel</button>
          <button id="s-save" class="btn btn-primary" type="button">Save Session</button>
        </div>
      `);
      if (!dlg) return;
      dlg.querySelector("#s-close").addEventListener("click", closeModal);
      dlg.querySelector("#s-cancel").addEventListener("click", closeModal);
      dlg.querySelector("#s-save").addEventListener("click", async () => {
        const res = await window.NebulaAPI.call("save_session", dlg.querySelector("#s-title").value);
        if (!res.ok) {
          showToast(res.error || "Save failed.", "err");
          return;
        }
        closeModal();
        renderMemoryList(res);
        showToast(res.message || "Session saved.", "ok");
      });
    });
    document.getElementById("btn-mem-clear")?.addEventListener("click", () => {
      const dlg = openModal(`
        <div class="modal-header"><h3>🧹 Clear All Memory</h3><button id="c-close" class="btn" type="button">✕</button></div>
        <p style="margin:0;color:var(--text-secondary);">Permanently wipe all long-term memories, short-term turns, and saved sessions?</p>
        <div class="modal-actions">
          <button id="c-cancel" class="btn" type="button">Cancel</button>
          <button id="c-yes" class="btn btn-danger" type="button">Clear All</button>
        </div>
      `);
      if (!dlg) return;
      dlg.querySelector("#c-close").addEventListener("click", closeModal);
      dlg.querySelector("#c-cancel").addEventListener("click", closeModal);
      dlg.querySelector("#c-yes").addEventListener("click", async () => {
        const res = await window.NebulaAPI.call("clear_memory");
        closeModal();
        renderMemoryList(res);
        showToast(res.message || "Cleared memory.", "warn");
      });
    });

    window.NebulaNav.registerHook("memory", () => refreshMemory());
  }

  window.NebulaMemory = { initMemory, refreshMemory };
})();
