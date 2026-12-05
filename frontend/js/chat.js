(function () {
  "use strict";

  const { escapeHtml, showToast, setActivity, copyText } = window.NebulaUI;

  let activeRequestId = null;
  let activeStreamRaw = "";
  let activeBubbleEl = null;
  let lastAssistantReply = "";

  function highlightCode(rawCode) {
    const escaped = escapeHtml(rawCode);
    return escaped.replace(
      /(#[^\n]*|\/\/[^\n]*|&quot;(?:\\.|[^&])*?&quot;|&#39;(?:\\.|[^&])*?&#39;|\b(?:def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|yield|in|and|or|not|True|False|None|const|let|var|function|public|private|int|str|float|bool)\b|\b\d+(?:\.\d+)?\b)/g,
      (m) => {
        if (m.startsWith("#") || m.startsWith("//")) return `<span class="tok-cmt">${m}</span>`;
        if (m.startsWith("&quot;") || m.startsWith("&#39;")) return `<span class="tok-str">${m}</span>`;
        if (/^\d/.test(m)) return `<span class="tok-num">${m}</span>`;
        return `<span class="tok-kw">${m}</span>`;
      }
    );
  }

  function formatInlineMarkdown(raw) {
    let text = escapeHtml(raw);
    text = text.replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>');
    text = text.replace(/\*\*\*([^*\n]+)\*\*\*/g, "<strong><em>$1</em></strong>");
    text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/(^|\s)\*([^*\n]+)\*(?=\s|$|[.,!?:;])/g, "$1<em>$2</em>");
    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2" style="color: var(--accent-secondary);">$1 ($2)</a>');
    return text;
  }

  function renderMarkdown(markdownText) {
    const lines = String(markdownText || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inCode = false;
    let codeLang = "";
    let codeLines = [];
    let listType = null;

    const closeList = () => {
      if (listType) {
        out.push(`</${listType}>`);
        listType = null;
      }
    };

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (trimmed.startsWith("```")) {
        closeList();
        if (!inCode) {
          inCode = true;
          codeLang = trimmed.slice(3).trim() || "code";
          codeLines = [];
        } else {
          const joined = codeLines.join("\n");
          const codeHtml = highlightCode(joined);
          out.push(
            `<div class="code-block-wrap"><div class="code-block-header"><span>${escapeHtml(codeLang)}</span><button class="btn msg-action-btn btn-copy-code" data-code="${escapeHtml(joined)}" type="button">Copy Code</button></div><pre><code>${codeHtml}</code></pre></div>`
          );
          inCode = false;
        }
        continue;
      }

      if (inCode) {
        codeLines.push(rawLine);
        continue;
      }

      if (!trimmed) {
        closeList();
        continue;
      }

      if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        closeList();
        out.push('<hr style="border: none; border-top: 1px solid var(--border-glass); margin: 8px 0;" />');
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        closeList();
        const lvl = hMatch[1].length;
        out.push(`<h${lvl}>${formatInlineMarkdown(hMatch[2])}</h${lvl}>`);
        continue;
      }

      const qMatch = trimmed.match(/^>\s*(.+)$/);
      if (qMatch) {
        closeList();
        out.push(`<blockquote>${formatInlineMarkdown(qMatch[1])}</blockquote>`);
        continue;
      }

      const ulMatch = rawLine.match(/^\s*[-*•+]\s+(.+)$/);
      if (ulMatch) {
        if (listType !== "ul") {
          closeList();
          listType = "ul";
          out.push("<ul>");
        }
        out.push(`<li>${formatInlineMarkdown(ulMatch[1])}</li>`);
        continue;
      }

      const olMatch = rawLine.match(/^\s*\d+\.\s+(.+)$/);
      if (olMatch) {
        if (listType !== "ol") {
          closeList();
          listType = "ol";
          out.push("<ol>");
        }
        out.push(`<li>${formatInlineMarkdown(olMatch[1])}</li>`);
        continue;
      }

      closeList();
      out.push(`<p>${formatInlineMarkdown(rawLine)}</p>`);
    }

    if (inCode && codeLines.length) {
      const joined = codeLines.join("\n");
      out.push(`<div class="code-block-wrap"><pre><code>${highlightCode(joined)}</code></pre></div>`);
    }
    closeList();
    return out.join("");
  }

  function wireCopyButtons(container) {
    container.querySelectorAll(".btn-copy-code").forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", () => copyText(btn.dataset.code || ""));
    });
  }

  function appendMessage(role, content, isStreamingPlaceholder = false) {
    const box = document.getElementById("chat-messages");
    if (!box) return null;

    const row = document.createElement("div");
    row.className = `msg-row ${role}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    meta.textContent = role === "user" ? "You" : "OfflineMind";

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    if (isStreamingPlaceholder) {
      bubble.innerHTML = '<div class="thinking-dots"><span class="thinking-pulse"></span><span>Thinking...</span></div>';
    } else if (role === "user") {
      bubble.textContent = String(content || "");
    } else {
      bubble.innerHTML = renderMarkdown(content);
      wireCopyButtons(bubble);
    }

    row.appendChild(meta);
    row.appendChild(bubble);

    if (role === "assistant" && !isStreamingPlaceholder && String(content || "").trim()) {
      const actions = document.createElement("div");
      actions.className = "msg-actions";
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "btn msg-action-btn";
      copyBtn.textContent = "📋 Copy";
      copyBtn.addEventListener("click", () => copyText(content));
      actions.appendChild(copyBtn);
      row.appendChild(actions);
    }

    box.appendChild(row);
    box.scrollTop = box.scrollHeight;
    return row;
  }

  function setAttachmentUI(att) {
    const row = document.getElementById("chat-attachment-row");
    const lbl = document.getElementById("chat-attachment-label");
    if (!row || !lbl) return;
    if (att && att.name) {
      lbl.textContent = `📄 Attached: ${att.name}`;
      row.classList.add("visible");
    } else {
      lbl.textContent = "";
      row.classList.remove("visible");
    }
  }

  function setStreamingControls(streaming) {
    const sendBtn = document.getElementById("btn-chat-send");
    const stopBtn = document.getElementById("btn-chat-stop");
    if (sendBtn) sendBtn.disabled = streaming;
    if (stopBtn) stopBtn.disabled = !streaming;
  }

  function collapseShortcuts(collapsed) {
    const grid = document.getElementById("chat-shortcuts");
    if (grid) grid.classList.toggle("collapsed", Boolean(collapsed));
  }

  async function sendCurrentMessage() {
    const input = document.getElementById("chat-input");
    if (!input) return;
    const query = input.value.trim();
    if (!query) return;

    collapseShortcuts(true);
    const attLabel = document.getElementById("chat-attachment-label")?.textContent || "";
    const displayText = attLabel ? `${query}  [${attLabel}]` : query;
    input.value = "";
    appendMessage("user", displayText);

    setStreamingControls(true);
    setActivity("Generating response with local assistant...");
    activeStreamRaw = "";
    activeBubbleEl = appendMessage("assistant", "", true);

    const res = await window.NebulaAPI.call("send_message", query, "");
    if (!res.ok) {
      setStreamingControls(false);
      setActivity("Ready");
      if (activeBubbleEl) {
        activeBubbleEl.querySelector(".msg-bubble").textContent = `Error: ${res.error || "Unable to send message."}`;
      }
      activeBubbleEl = null;
      showToast(res.error || "Failed to send message.", "err");
      return;
    }
    activeRequestId = res.request_id;
    setAttachmentUI(null);
  }

  async function resetChat() {
    const res = await window.NebulaAPI.call("new_chat");
    if (res.ok) {
      const box = document.getElementById("chat-messages");
      if (box) box.innerHTML = "";
      collapseShortcuts(false);
      lastAssistantReply = "";
      appendMessage("assistant", "Started a fresh conversation. Short-term context cleared.");
      showToast("Started new conversation.", "ok");
    }
  }

  async function initChat() {
    const input = document.getElementById("chat-input");
    const sendBtn = document.getElementById("btn-chat-send");
    const stopBtn = document.getElementById("btn-chat-stop");
    const attachBtn = document.getElementById("btn-chat-attach");
    const clearAttBtn = document.getElementById("btn-clear-attachment");
    const copyLastBtn = document.getElementById("btn-chat-copy-last");
    const sideNewBtn = document.getElementById("btn-sidebar-new-chat");

    sendBtn?.addEventListener("click", sendCurrentMessage);
    input?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendCurrentMessage();
      }
    });
    stopBtn?.addEventListener("click", async () => {
      await window.NebulaAPI.call("stop_generation");
      stopBtn.disabled = true;
      setActivity("Stopping generation...");
    });
    attachBtn?.addEventListener("click", async () => {
      const res = await window.NebulaAPI.call("pick_chat_attachment");
      if (res.ok && res.attached_doc) {
        setAttachmentUI(res.attached_doc);
      } else if (res.error) {
        showToast(res.error, "err");
      }
    });
    clearAttBtn?.addEventListener("click", async () => {
      await window.NebulaAPI.call("clear_attachment");
      setAttachmentUI(null);
    });
    copyLastBtn?.addEventListener("click", () => {
      if (lastAssistantReply) copyText(lastAssistantReply);
      else showToast("No assistant reply to copy yet.", "warn");
    });
    sideNewBtn?.addEventListener("click", () => {
      window.NebulaNav.showView("chat");
      resetChat();
    });

    document.querySelectorAll(".shortcut-card").forEach((card) => {
      card.addEventListener("click", () => {
        const key = card.dataset.shortcut;
        if (key === "ask") {
          input?.focus();
        } else if (key === "remember") {
          if (input) {
            input.value = "Remember that ";
            input.focus();
          }
        } else if (key === "docs") {
          attachBtn?.click();
        } else if (key === "plan") {
          window.NebulaNav.showView("planner");
        }
      });
    });

    window.NebulaAPI.on("attachment_changed", (data) => {
      setAttachmentUI(data.attached_doc || null);
    });

    window.NebulaAPI.on("chat_chunk", (data) => {
      if (!activeBubbleEl || (activeRequestId && data.request_id !== activeRequestId)) return;
      activeStreamRaw += String(data.chunk || "");
      const bubble = activeBubbleEl.querySelector(".msg-bubble");
      if (bubble) {
        bubble.innerHTML = renderMarkdown(activeStreamRaw);
        wireCopyButtons(bubble);
      }
      const box = document.getElementById("chat-messages");
      if (box) box.scrollTop = box.scrollHeight;
    });

    window.NebulaAPI.on("chat_complete", (data) => {
      if (activeRequestId && data.request_id !== activeRequestId) return;
      const finalText = String(data.full_text || activeStreamRaw || "").trim();
      if (activeBubbleEl) {
        const bubble = activeBubbleEl.querySelector(".msg-bubble");
        if (bubble) {
          bubble.innerHTML = finalText ? renderMarkdown(finalText) : "<p>No response generated.</p>";
          wireCopyButtons(bubble);
        }
        if (finalText && !activeBubbleEl.querySelector(".msg-actions")) {
          const actions = document.createElement("div");
          actions.className = "msg-actions";
          const copyBtn = document.createElement("button");
          copyBtn.type = "button";
          copyBtn.className = "btn msg-action-btn";
          copyBtn.textContent = "📋 Copy";
          copyBtn.addEventListener("click", () => copyText(finalText));
          actions.appendChild(copyBtn);
          activeBubbleEl.appendChild(actions);
        }
      }
      if (finalText) lastAssistantReply = finalText;
      activeBubbleEl = null;
      activeRequestId = null;
      setStreamingControls(false);
      setActivity(data.stopped ? "Generation stopped" : "OfflineMind Nebula Workspace ready");
    });

    const conv = await window.NebulaAPI.call("get_conversations");
    if (conv.ok) {
      setAttachmentUI(conv.attached_doc || null);
      if (Array.isArray(conv.messages) && conv.messages.length > 0) {
        collapseShortcuts(true);
        for (const turn of conv.messages) {
          appendMessage(turn.role === "user" ? "user" : "assistant", turn.content);
          if (turn.role !== "user") lastAssistantReply = turn.content;
        }
      } else {
        appendMessage(
          "assistant",
          "OfflineMind is running locally. Ask a question, attach a document for RAG, save important memories, or generate a multi-step plan."
        );
      }
    }
  }

  window.NebulaChat = { initChat, setAttachmentUI };
})();
