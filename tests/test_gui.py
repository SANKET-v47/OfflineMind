"""Smoke and integration tests for OfflineMind Modern Desktop GUI."""

from __future__ import annotations
import time
import tkinter as tk
from unittest.mock import MagicMock, patch
import pytest


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.withdraw()
        root.destroy()
        return True
    except tk.TclError:
        return False


pytestmark = pytest.mark.skipif(
    not _tk_available(),
    reason="Tkinter display environment is unavailable in headless mode.",
)


@pytest.fixture
def isolated_gui(tmp_path, monkeypatch):
    import offlinemind.core.orchestrator as orch_mod
    import offlinemind.tools.manager as tm_mod
    import offlinemind.ui.gui_app as gui_mod

    monkeypatch.setattr(gui_mod, "DB_PATH", tmp_path / "gui_test.db")
    monkeypatch.setattr(gui_mod, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(gui_mod, "SEED_DATA_PATH", tmp_path / "no_seed.json")
    monkeypatch.setattr(gui_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(orch_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(tm_mod, "DATA_DIR", tmp_path)

    mock_provider = MagicMock()
    mock_provider.is_available.return_value = False
    mock_provider.list_models.return_value = ["llama3.2:3b"]
    mock_provider.model_name = "llama3.2:3b"
    mock_mgr = MagicMock()
    mock_mgr.active_provider = mock_provider
    mock_mgr.active_model = "llama3.2:3b"
    mock_mgr.get_status.return_value = {
        "provider": "ollama",
        "configured_model": "llama3.2:3b",
        "is_available": False,
        "installed_models": ["llama3.2:3b"],
    }

    monkeypatch.setattr(gui_mod, "LLMService", lambda: MagicMock(model="llama3.2:3b", model_mgr=mock_mgr, is_ollama_available=lambda: False))

    app = gui_mod.OfflineMindGUI()
    app.withdraw()
    app.update()
    yield app

    app._on_close()


def _pump_until(app, predicate, timeout_sec: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    matched = [False]

    def _check():
        if predicate():
            matched[0] = True
            app.quit()
            return
        if time.monotonic() >= deadline:
            app.quit()
            return
        app.after(25, _check)

    app.after(10, _check)
    app.mainloop()
    return matched[0] or predicate()


def test_gui_all_eight_sidebar_views_and_modals(isolated_gui, tmp_path):
    app = isolated_gui

    # Verify all 8 sidebar navigation views switch cleanly without errors
    expected_keys = ["chat", "memory", "documents", "tools", "planner", "status", "settings", "about"]
    assert list(app._views.keys()) == expected_keys
    for key in expected_keys:
        app.show_view(key)
        app.update()
        assert app._active_view_key == key

    # Single unified connectivity monitor (no separate ConnectivityMonitor thread)
    assert app.monitor is app.orchestrator.net_mgr

    # Toggle web and offline controls
    assert app.web_enabled_var.get() is True
    app._on_toggle_web_clicked()
    assert app.web_enabled_var.get() is False
    assert app.orchestrator.web_search_enabled is False
    app._on_toggle_offline_clicked()
    assert app.monitor.is_simulated_offline() is True
    assert app.orchestrator.net_mgr.is_force_offline() is True

    # Test Memory view displays real stored facts
    app.orchestrator.memory_mgr.remember_fact("user_name", "Sanket")
    app.show_view("memory")
    app.update()
    rows = [app.mem_tree.item(r)["values"] for r in app.mem_tree.get_children()]
    assert any(r[0] == "user_name" and r[1] == "Sanket" for r in rows)

    # Test Documents (RAG) view lists & searches real documents
    doc_file = tmp_path / "notes.txt"
    doc_file.write_text("OfflineMind uses deterministic blake2b RAG vectors.", encoding="utf-8")
    app.orchestrator.vector_store.add_document(doc_file)
    app.show_view("documents")
    app.update()
    assert len(app.doc_tree.get_children()) == 1
    app.rag_query_entry.insert(0, "blake2b RAG vectors")
    app._search_rag_chunks()
    assert "notes.txt" in app.rag_results_box.get("1.0", tk.END)

    # Test Planner view generates and executes real non-simulated plan
    app.show_view("planner")
    app._generate_plan_action()
    assert app._current_plan is not None and len(app._current_plan.steps) > 0
    app._execute_plan_action()
    assert _pump_until(app, lambda: "Plan Execution Successful" in app.plan_log_box.get("1.0", tk.END))
    assert "Completed action" not in app.plan_log_box.get("1.0", tk.END)

    # Test Tools view runs real calculator tool and renders audit log
    app.show_view("tools")
    app.tool_listbox.selection_clear(0, tk.END)
    app.tool_listbox.selection_set(0)  # calculator
    app.tool_arg_entry.insert(0, "7 * 9")
    app._run_selected_tool()
    assert _pump_until(app, lambda: "output=63" in app.tool_output_box.get("1.0", tk.END))

    # Test Settings view model list and database backup snapshot
    app.show_view("settings")
    app.update()
    assert app.model_combo.get() == "llama3.2:3b"
    with patch("offlinemind.ui.gui_app.messagebox.showinfo"):
        app._create_backup_action()
    assert len(app.bm.list_backups()) == 1

    # Test About view displays real paths
    app.show_view("about")
    app.update()

    # Test System Status telemetry is populated from real tools
    app.show_view("status")
    app.update()
    status_dump = app.status_text.get("1.0", tk.END)
    assert "disk_total_gb" in status_dump
    assert "strict_tokens: True" in status_dump

    # Test modals (History, Review, AddFact, Import) open and close cleanly
    for opener in (app._show_history_window, app._show_review_window, app._show_add_fact_window, app._show_import_window):
        before = set(app.winfo_children())
        opener()
        app.update()
        after = [w for w in app.winfo_children() if w not in before]
        assert len(after) == 1
        after[0].destroy()
        app.update()


def test_gui_chat_and_threadsafe_tool_approval_rejection_and_approval(isolated_gui, tmp_path):
    app = isolated_gui
    app.show_view("chat")

    # 1. Greeting & Calculator through GUI chat
    app.entry_query.insert(0, "hi")
    app._on_send_clicked()
    assert _pump_until(app, lambda: "How can I help you today?" in app.chat_display.get("1.0", tk.END))

    app.entry_query.insert(0, "please compute 15 * 4")
    app._on_send_clicked()
    assert _pump_until(app, lambda: "60" in app.chat_display.get("1.0", tk.END))

    # 2. Thread-safe ToolApprovalDialog rejection preserves file on disk
    victim = tmp_path / "gui_victim.txt"
    victim.write_text("important data", encoding="utf-8")

    seen_prompts = []

    class _RejectDialog:
        def __init__(self, _parent, prompt):
            seen_prompts.append(prompt)
            self.approved = False

    def _auto_reject(parent, prompt):
        dlg = _RejectDialog(parent, prompt)
        return dlg

    with patch("offlinemind.ui.gui_app.ToolApprovalDialog", side_effect=_auto_reject), \
         patch.object(app, "wait_window", return_value=None):
        app.entry_query.insert(0, f"delete file {victim}")
        app._on_send_clicked()
        assert _pump_until(app, lambda: "rejected by user" in app.chat_display.get("1.0", tk.END).lower())
        assert victim.exists()
        assert len(seen_prompts) == 1
        assert str(victim.resolve()) in seen_prompts[0]

    # 3. Thread-safe ToolApprovalDialog approval deletes exact file via single-use token
    class _ApproveDialog:
        def __init__(self, _parent, prompt):
            seen_prompts.append(prompt)
            self.approved = True

    with patch("offlinemind.ui.gui_app.ToolApprovalDialog", side_effect=lambda p, txt: _ApproveDialog(p, txt)), \
         patch.object(app, "wait_window", return_value=None):
        app.entry_query.insert(0, f"delete file {victim}")
        app._on_send_clicked()
        assert _pump_until(app, lambda: "File Deleted" in app.chat_display.get("1.0", tk.END))
        assert not victim.exists()


def test_gui_professional_welcome_and_markdown_rendering(isolated_gui):
    app = isolated_gui

    # Priority 1: Welcome header & subtitle contain no hardcoded student info
    assert app.welcome_lbl.cget("text") == "Welcome to OfflineMind"
    transcript = app.chat_display.get("1.0", tk.END)
    assert "Welcome to OfflineMind" in transcript
    assert "Your private AI assistant. Ask questions, explore documents, remember important information, and organize tasks." in transcript
    assert "**Welcome to OfflineMind**" not in transcript

    # Priority 4: Markdown headings, bold, lists, inline code, and code blocks render cleanly without raw markers
    sample_md = (
        "### Overview\n"
        "Here is **important** `inline_code` info:\n"
        "- First item\n"
        "- Second **bold** item\n"
        "```python\n"
        "x = 42\n"
        "```\n"
    )
    app._prepare_assistant_bubble()
    app._append_stream_chunk(sample_md)
    app._finish_assistant_stream()
    app.update()

    rendered = app.chat_display.get("1.0", tk.END)
    assert "Overview" in rendered
    assert "important" in rendered
    assert "inline_code" in rendered
    assert "x = 42" in rendered
    assert "###" not in rendered
    assert "**important**" not in rendered
    assert "```" not in rendered
