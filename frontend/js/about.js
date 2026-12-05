(function () {
  "use strict";

  const { escapeHtml } = window.NebulaUI;

  async function refreshAbout() {
    const container = document.getElementById("about-content");
    if (!container) return;
    const res = await window.NebulaAPI.call("get_about_info");
    if (!res.ok) {
      container.innerHTML = `<div class="glass-card">Unable to load About metadata: ${escapeHtml(res.error)}</div>`;
      return;
    }

    const rt = res.runtime || {};
    container.innerHTML = `
      <div class="glass-card glow">
        <h2 style="margin:0 0 4px;">🧠 ${escapeHtml(res.name)} <span class="pill purple">v${escapeHtml(res.version)}</span></h2>
        <p style="margin:0;color:var(--text-secondary);">${escapeHtml(res.team)} • ${escapeHtml(res.architecture)}</p>
      </div>
      <div class="glass-card">
        <strong>Included Desktop Capabilities</strong>
        <ul class="about-list">${(res.features || []).map((f) => `<li>${escapeHtml(f)}</li>`).join("")}</ul>
      </div>
      <div class="glass-card">
        <strong>Local-First &amp; Security Guarantees</strong>
        <ul class="about-list">${(res.security_guarantees || []).map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>
      </div>
      <div class="glass-card">
        <strong>Runtime Paths</strong>
        <div class="audit-console" style="margin-top:8px;">Python: ${escapeHtml(rt.python)}
Platform: ${escapeHtml(rt.platform)}
Data Dir: ${escapeHtml(rt.data_dir)}
Database: ${escapeHtml(rt.database)}
Audit Log: ${escapeHtml(rt.audit_log)}</div>
      </div>
    `;
  }

  function initAbout() {
    window.NebulaNav.registerHook("about", refreshAbout);
  }

  window.NebulaAbout = { initAbout, refreshAbout };
})();
