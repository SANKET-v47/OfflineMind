(function () {
  "use strict";

  const { escapeHtml, showToast } = window.NebulaUI;

  function badgeClassForState(state) {
    if (state === "completed") return "ok";
    if (state === "running") return "purple";
    if (state === "failed") return "err";
    if (state === "rejected" || state === "blocked") return "warn";
    return "";
  }

  function renderPlan(plan) {
    const list = document.getElementById("planner-steps-list");
    const modeBadge = document.getElementById("planner-mode-badge");
    const goalInput = document.getElementById("planner-goal-input");
    if (!list) return;

    if (plan && plan.goal && goalInput && document.activeElement !== goalInput) {
      goalInput.value = plan.goal;
    }

    if (!plan || !Array.isArray(plan.steps) || !plan.steps.length) {
      if (modeBadge) {
        modeBadge.className = "pill";
        modeBadge.textContent = "Ready to Plan";
      }
      list.innerHTML =
        '<div class="empty-state glass-card">Enter a goal or study topic above and click <strong>⚡ Generate Plan</strong>.</div>';
      return;
    }

    if (modeBadge) {
      if (!plan.is_executable) {
        modeBadge.className = "pill warn";
        modeBadge.textContent = "📚 Study Schedule (Non-Executable)";
      } else {
        modeBadge.className = "pill purple";
        modeBadge.textContent = `⚡ Executable ${String(plan.category || "task").replace("_", " ").toUpperCase()} Plan`;
      }
    }

    list.innerHTML = plan.steps
      .map((s) => {
        const st = String(s.state || "pending").toLowerCase();
        return `
        <div class="plan-step-card state-${escapeHtml(st)}">
          <div class="plan-step-head">
            <div class="plan-step-left">
              <span class="pill purple">Step ${Number(s.step_id)}</span>
              <strong>${escapeHtml(s.title)}</strong>
            </div>
            <div class="plan-step-right">
              <span style="font-size:12px;color:var(--text-muted);">${escapeHtml(s.tool_name || "")}</span>
              <span class="pill">${escapeHtml(String(s.action_type || "").toUpperCase())}</span>
              <span class="pill ${badgeClassForState(st)}">${escapeHtml(st.toUpperCase())}</span>
            </div>
          </div>
          <div class="plan-step-desc">${escapeHtml(s.description)}</div>
        </div>`;
      })
      .join("");
  }

  function setBusy(busy) {
    const genBtn = document.getElementById("btn-plan-generate");
    const execBtn = document.getElementById("btn-plan-execute");
    if (genBtn) genBtn.disabled = busy;
    if (execBtn) execBtn.disabled = busy;
  }

  function initPlanner() {
    const logEl = document.getElementById("planner-log-console");
    const goalInput = document.getElementById("planner-goal-input");

    document.getElementById("btn-plan-generate")?.addEventListener("click", async () => {
      const goal = goalInput?.value || "";
      if (logEl) logEl.textContent = `Generating structured plan for: ${goal.trim()}...`;
      const res = await window.NebulaAPI.call("generate_plan", goal);
      if (!res.ok) {
        if (logEl) logEl.textContent = `[Validation Error]: ${res.error}`;
        showToast(res.error || "Invalid task goal.", "warn");
      }
    });

    document.getElementById("btn-plan-execute")?.addEventListener("click", async () => {
      const goal = goalInput?.value || "";
      if (logEl) logEl.textContent = "";
      const res = await window.NebulaAPI.call("execute_plan", goal);
      if (!res.ok) {
        if (logEl) logEl.textContent = `[Validation Error]: ${res.error}`;
        showToast(res.error || "Invalid task goal.", "warn");
      }
    });

    window.NebulaAPI.on("planner_busy", (data) => {
      setBusy(Boolean(data.busy));
    });

    window.NebulaAPI.on("planner_log", (data) => {
      if (!logEl) return;
      logEl.textContent += String(data.chunk || "");
      logEl.scrollTop = logEl.scrollHeight;
    });

    window.NebulaAPI.on("planner_updated", (data) => {
      setBusy(Boolean(data.busy));
      if (data.error) {
        if (logEl) logEl.textContent = `[Planning Error]: ${data.error}`;
        showToast(data.error, "err");
        return;
      }
      renderPlan(data.plan);
      if (data.advisory_only && data.notice) {
        showToast("Learning schedule displayed (tool execution skipped).", "warn");
      } else if (!data.busy && data.plan) {
        if (logEl && !logEl.textContent.trim()) {
          logEl.textContent = `Generated ${data.plan.category} plan with ${data.plan.steps.length} steps.`;
        }
      }
    });

    window.NebulaNav.registerHook("planner", async () => {
      const res = await window.NebulaAPI.call("get_plan");
      if (res.ok) {
        renderPlan(res.plan);
        setBusy(Boolean(res.busy));
      }
    });

    renderPlan(null);
  }

  window.NebulaPlanner = { initPlanner, renderPlan };
})();
