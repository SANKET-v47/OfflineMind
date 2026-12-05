(function () {
  "use strict";

  const { escapeHtml, showToast } = window.NebulaUI;
  let selectedDocId = null;

  function fileIconFor(ext) {
    const map = { ".pdf": "📕", ".docx": "📘", ".md": "📝", ".py": "🐍", ".json": "🗂️", ".csv": "📊" };
    return map[String(ext || "").toLowerCase()] || "📄";
  }

  function renderDocuments(res) {
    const list = document.getElementById("doc-cards-list");
    const countLbl = document.getElementById("doc-count-label");
    if (!list) return;
    if (!res.ok) {
      showToast(res.error || "Unable to load documents.", "err");
      return;
    }

    const docs = res.documents || [];
    if (countLbl) countLbl.textContent = `Indexed Documents (${docs.length})`;

    if (!docs.length) {
      list.innerHTML = '<div class="empty-state glass-card">No documents indexed yet. Drop or upload a PDF, TXT, DOCX, MD, or CSV file above.</div>';
      return;
    }

    list.innerHTML = docs
      .map((d) => {
        const ext = String(d.extension || "");
        const selClass = d.doc_id === selectedDocId ? " selected" : "";
        return `
        <div class="doc-card${selClass}" data-id="${escapeHtml(d.doc_id)}">
          <div class="doc-card-main">
            <div class="doc-card-title">${fileIconFor(ext)} ${escapeHtml(d.name)}</div>
            <div class="doc-card-meta">${escapeHtml(ext.replace(".", "").toUpperCase() || "FILE")} • ${Number(d.chunk_count || 0)} chunks • ${Number(d.char_count || 0).toLocaleString()} chars</div>
          </div>
          <div class="doc-card-actions">
            <span class="pill ok">✓ Indexed</span>
            <button class="btn btn-blue btn-doc-ask" type="button" data-id="${escapeHtml(d.doc_id)}">💬 Ask About Doc</button>
            <button class="btn btn-danger btn-doc-del" type="button" data-id="${escapeHtml(d.doc_id)}">🗑️ Remove</button>
          </div>
        </div>`;
      })
      .join("");

    list.querySelectorAll(".doc-card").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        selectedDocId = card.dataset.id;
        list.querySelectorAll(".doc-card").forEach((c) => c.classList.toggle("selected", c.dataset.id === selectedDocId));
      });
    });

    list.querySelectorAll(".btn-doc-ask").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const resAtt = await window.NebulaAPI.call("set_attached_document", btn.dataset.id);
        if (!resAtt.ok) {
          showToast(resAtt.error || "Could not attach document.", "err");
          return;
        }
        window.NebulaNav.showView("chat");
        document.getElementById("chat-input")?.focus();
      });
    });

    list.querySelectorAll(".btn-doc-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const resDel = await window.NebulaAPI.call("delete_document", btn.dataset.id);
        if (!resDel.ok) {
          showToast(resDel.error || "Remove failed.", "err");
          return;
        }
        renderDocuments(resDel);
        showToast(resDel.message || "Document removed.", "ok");
      });
    });
  }

  async function refreshDocuments() {
    const res = await window.NebulaAPI.call("list_documents");
    renderDocuments(res);
  }

  function handleDropFiles(fileList) {
    if (!fileList || !fileList.length) return;
    const file = fileList[0];
    const reader = new FileReader();
    reader.onload = async () => {
      const b64 = typeof reader.result === "string" ? reader.result : "";
      const res = await window.NebulaAPI.call("upload_document_content", file.name, b64);
      if (!res.ok) showToast(res.error || "Upload failed.", "err");
    };
    reader.readAsDataURL(file);
  }

  async function searchChunks() {
    const q = document.getElementById("rag-search-input")?.value || "";
    const out = document.getElementById("rag-chunks-results");
    if (!out) return;
    const res = await window.NebulaAPI.call("query_document", q, 4);
    if (!res.ok) {
      out.innerHTML = `<div class="rag-hit">${escapeHtml(res.error)}</div>`;
      return;
    }
    if (!res.hits.length) {
      out.innerHTML = '<div class="rag-hit">No matching document chunks found.</div>';
      return;
    }
    out.innerHTML = res.hits
      .map(
        (h, i) => `
      <div class="rag-hit">
        <div class="rag-hit-head">[${i + 1}] ${escapeHtml(h.doc_name)} • Chunk #${Number(h.chunk_index) + 1} • Score=${escapeHtml(h.score)}</div>
        <div>${escapeHtml(h.text.slice(0, 320))}</div>
      </div>`
      )
      .join("");
  }

  function initDocuments() {
    const dropzone = document.getElementById("doc-dropzone");
    const uploadBtn = document.getElementById("btn-doc-upload");
    const progressWrap = document.getElementById("doc-progress-wrap");
    const statusLbl = document.getElementById("doc-status-label");

    uploadBtn?.addEventListener("click", async (e) => {
      e.stopPropagation();
      const res = await window.NebulaAPI.call("pick_and_upload_document");
      if (res.error) showToast(res.error, "err");
    });

    dropzone?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("pick_and_upload_document");
      if (res.error) showToast(res.error, "err");
    });

    dropzone?.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("drag-over");
    });
    dropzone?.addEventListener("dragleave", () => dropzone.classList.remove("drag-over"));
    dropzone?.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag-over");
      handleDropFiles(e.dataTransfer?.files);
    });

    document.getElementById("btn-doc-refresh")?.addEventListener("click", refreshDocuments);
    document.getElementById("btn-rag-search")?.addEventListener("click", searchChunks);
    document.getElementById("rag-search-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") searchChunks();
    });

    window.NebulaAPI.on("document_progress", (data) => {
      if (progressWrap) progressWrap.style.display = "block";
      if (statusLbl) statusLbl.textContent = `Indexing '${data.filename || "document"}'...`;
    });

    window.NebulaAPI.on("document_indexed", (data) => {
      if (progressWrap) progressWrap.style.display = "none";
      if (statusLbl) statusLbl.textContent = `✓ Indexed '${data.filename}' (${data.chunk_count} chunks).`;
      renderDocuments({ ok: true, documents: data.documents || [] });
      showToast(`Indexed '${data.filename}' (${data.chunk_count} chunks).`, "ok");
    });

    window.NebulaAPI.on("document_error", (data) => {
      if (progressWrap) progressWrap.style.display = "none";
      if (statusLbl) statusLbl.textContent = `✕ Failed: ${data.error || "Unable to index"}`;
      showToast(data.error || "Document indexing failed.", "err");
    });

    window.NebulaNav.registerHook("documents", refreshDocuments);
  }

  window.NebulaDocuments = { initDocuments, refreshDocuments };
})();
