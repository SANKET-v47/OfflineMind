(function () {
  "use strict";

  const { escapeHtml, showToast } = window.NebulaUI;

  const TOOL_ICONS = {
    calculator: "🧮",
    system_info: "💻",
    time_tool: "🕒",
    app_launcher: "🚀",
    read_file: "📖",
    write_file: "📝",
    delete_file: "🗑️",
  };

  let toolsCatalog = [];
  let selectedTool = null;
  let pendingToken = null;

  function updateRequestPreview() {
    const badge = document.getElementById("tool-req-badge");
    const descEl = document.getElementById("tool-selected-desc");
    const propEl = document.getElementById("tool-proposed-action");
    const tgtEl = document.getElementById("tool-target-resource");
    const hintEl = document.getElementById("tool-arg-hint");
    const argVal = document.getElementById("tool-arg-input")?.value.trim() || "";

    if (!selectedTool) return;
    const icon = TOOL_ICONS[selectedTool.name] || "🛠️";
    if (descEl) descEl.textContent = selectedTool.description;
    if (hintEl) hintEl.textContent = selectedTool.arg_hint || "Argument:";
    if (propEl) propEl.innerHTML = `<strong>Proposed Action:</strong> ${icon} ${escapeHtml(selectedTool.name)}`;

    const targetDisplay = argVal
      ? argVal
      : selectedTool.name === "system_info" || selectedTool.name === "time_tool"
      ? "(system telemetry)"
      : "(enter argument below)";
    if (tgtEl) tgtEl.textContent = `Target Resource: ${targetDisplay}`;

    if (badge) {
      if (selectedTool.requires_approval) {
        badge.className = "pill warn";
        badge.textContent = "Approval Required";
      } else {
        badge.className = "pill ok";
        badge.textContent = "Safe / Whitelisted";
      }
    }
  }

  function setPendingButtons(enabled) {
    const appBtn = document.getElementById("btn-tool-approve");
    const rejBtn = document.getElementById("btn-tool-reject");
    if (appBtn) appBtn.disabled = !enabled;
    if (rejBtn) rejBtn.disabled = !enabled;
  }

  function renderCatalog() {
    const list = document.getElementById("tools-catalog-list");
    if (!list) return;

    list.innerHTML = toolsCatalog
      .map((t) => {
        const icon = TOOL_ICONS[t.name] || "🛠️";
        const sel = selectedTool && selectedTool.name === t.name ? " selected" : "";
        const permPill = t.requires_approval
          ? '<span class="pill warn">Approval Required</span>'
          : '<span class="pill ok">Safe</span>';
        const lastTxt = t.last_result ? t.last_result.summary : "Not run yet";
        return `
        <div class="tool-card${sel}" data-name="${escapeHtml(t.name)}">
          <div class="tool-card-top">
            <span class="tool-card-name">${icon} ${escapeHtml(t.name)}</span>
            ${permPill}
          </div>
          <div class="tool-card-desc">${escapeHtml(t.description)}</div>
          <div class="tool-card-result">Last result: ${escapeHtml(lastTxt)}</div>
        </div>`;
      })
      .join("");

    list.querySelectorAll(".tool-card").forEach((card) => {
      card.addEventListener("click", () => {
        const found = toolsCatalog.find((t) => t.name === card.dataset.name);
        if (!found) return;
        selectedTool = found;
        pendingToken = null;
        setPendingButtons(false);
        renderCatalog();
        updateRequestPreview();
      });
    });
  }

  function renderAudit(events, headerText = "") {
    const box = document.getElementById("tool-audit-console");
    if (!box) return;
    const lines = [];
    if (headerText) lines.push(headerText.trim(), "\n--- Recent Security Audit Events ---");
    for (const ev of events || []) {
      lines.push(
        `${String(ev.timestamp || "").slice(0, 19)} | ${ev.event_type} | ${ev.tool_name} (${ev.operation}) | ${ev.outcome} | ${ev.reason}`
      );
    }
    if (!lines.length) lines.push("No tool audit events recorded yet.");
    box.textContent = lines.join("\n");
  }

  function buildArgsForSelected() {
    if (!selectedTool) return {};
    const argVal = document.getElementById("tool-arg-input")?.value.trim() || "";
    const contentVal = document.getElementById("tool-content-input")?.value || "";
    if (selectedTool.name === "calculator") return { expression: argVal };
    if (selectedTool.name === "app_launcher") return { app_name: argVal };
    if (selectedTool.name === "read_file" || selectedTool.name === "delete_file") return { path: argVal };
    if (selectedTool.name === "write_file") return { path: argVal, content: contentVal };
    return {};
  }

  async function refreshTools() {
    const [catRes, auditRes] = await Promise.all([
      window.NebulaAPI.call("list_tools"),
      window.NebulaAPI.call("get_tool_audit", 25),
    ]);
    if (catRes.ok) {
      toolsCatalog = catRes.tools || [];
      if (!selectedTool && toolsCatalog.length) selectedTool = toolsCatalog[0];
      else if (selectedTool) selectedTool = toolsCatalog.find((t) => t.name === selectedTool.name) || toolsCatalog[0];
      renderCatalog();
      updateRequestPreview();
    }
    if (auditRes.ok) renderAudit(auditRes.events || []);
  }

  async function runSelectedTool() {
    if (!selectedTool) return;
    pendingToken = null;
    setPendingButtons(false);

    const runBtn = document.getElementById("btn-tool-run");
    if (runBtn) runBtn.disabled = true;
    const res = await window.NebulaAPI.call("execute_tool", selectedTool.name, buildArgsForSelected());
    if (runBtn) runBtn.disabled = false;

    if (!res.ok) {
      showToast(res.error || "Tool error.", "err");
      return;
    }

    if (res.requires_confirmation && res.approval_token) {
      pendingToken = res.approval_token;
      setPendingButtons(true);
      const propEl = document.getElementById("tool-proposed-action");
      if (propEl) propEl.innerHTML = `<strong>Proposed Action:</strong> ${escapeHtml(res.prompt || res.proposed_action)}`;
      renderAudit(res.audit || [], `[${res.tool_name}] Awaiting user approval (single-use token issued).`);
      showToast("Review request details and click Approve or Reject.", "warn");
    } else {
      const header = `[${res.tool_name}] success=${res.success}\noutput=${JSON.stringify(res.output)}\nerror=${res.error}`;
      renderAudit(res.audit || [], header);
      if (res.success) showToast(`${res.tool_name} completed.`, "ok");
      else showToast(res.error || `${res.tool_name} failed.`, "err");
    }
    await refreshToolsSummaryOnly();
  }

  async function refreshToolsSummaryOnly() {
    const catRes = await window.NebulaAPI.call("list_tools");
    if (catRes.ok) {
      toolsCatalog = catRes.tools || [];
      if (selectedTool) selectedTool = toolsCatalog.find((t) => t.name === selectedTool.name) || selectedTool;
      renderCatalog();
    }
  }

  function initTools() {
    document.getElementById("tool-arg-input")?.addEventListener("input", updateRequestPreview);
    document.getElementById("btn-tool-browse")?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("pick_tool_file");
      if (res.ok && res.path) {
        const el = document.getElementById("tool-arg-input");
        if (el) el.value = res.path;
        updateRequestPreview();
      }
    });
    document.getElementById("btn-tool-run")?.addEventListener("click", runSelectedTool);

    document.getElementById("btn-tool-approve")?.addEventListener("click", async () => {
      if (!pendingToken) return;
      const tok = pendingToken;
      pendingToken = null;
      setPendingButtons(false);
      const res = await window.NebulaAPI.call("approve_tool", tok);
      if (!res.ok) {
        showToast(res.error || "Approval failed.", "err");
        return;
      }
      renderAudit(
        res.audit || [],
        `[${res.tool_name}] success=${res.success}\noutput=${JSON.stringify(res.output)}\nerror=${res.error}`
      );
      if (res.success) showToast(`${res.tool_name} approved and executed.`, "ok");
      else showToast(res.error || "Approved execution failed.", "err");
      await refreshToolsSummaryOnly();
    });

    document.getElementById("btn-tool-reject")?.addEventListener("click", async () => {
      if (!pendingToken) return;
      const tok = pendingToken;
      pendingToken = null;
      setPendingButtons(false);
      const res = await window.NebulaAPI.call("reject_tool", tok, "Rejected in Nebula Tools panel");
      renderAudit(res.audit || [], `[${res.tool_name || "tool"}] Rejected by user.`);
      showToast("Operation rejected cleanly.", "warn");
      await refreshToolsSummaryOnly();
    });

    document.getElementById("btn-tool-audit-refresh")?.addEventListener("click", async () => {
      const auditRes = await window.NebulaAPI.call("get_tool_audit", 25);
      if (auditRes.ok) renderAudit(auditRes.events || []);
    });

    window.NebulaNav.registerHook("tools", refreshTools);
  }

  window.NebulaTools = { initTools, refreshTools };
})();
