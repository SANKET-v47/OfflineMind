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

    # Test Memory view renders real stored fact cards
    app.orchestrator.memory_mgr.remember_fact("user_name", "Alex")
    app.show_view("memory")
    app.update()
    assert ("user_name", "Alex") in app._memory_rows
    assert "user_name" in app._memory_cards

    # Test Documents (RAG) view lists document cards & searches real documents
    doc_file = tmp_path / "notes.txt"
    doc_file.write_text("OfflineMind uses deterministic blake2b RAG vectors.", encoding="utf-8")
    app.orchestrator.vector_store.add_document(doc_file)
    app.show_view("documents")
    app.update()
    assert len(app._doc_rows) == 1
    assert app.doc_count_hdr_lbl.cget("text") == "Indexed Documents (1)"
    app.rag_query_entry.insert(0, "blake2b RAG vectors")
    app._search_rag_chunks()
    assert "notes.txt" in app.rag_results_box.get("1.0", tk.END)

    # Test Planner view generates and executes real non-simulated plan
    app.show_view("planner")
    app._generate_plan_action()
    assert _pump_until(app, lambda: app._current_plan is not None and len(app._current_plan.steps) > 0)
    app._execute_plan_action()
    assert _pump_until(app, lambda: "Plan Execution Successful" in app.plan_log_box.get("1.0", tk.END))
    assert "Completed action" not in app.plan_log_box.get("1.0", tk.END)

    # Test Tools view selects calculator card cleanly and runs real tool
    app.show_view("tools")
    assert app._select_tool_by_name("calculator")
    app.tool_arg_entry.insert(0, "7 * 9")
    app._run_selected_tool()
    assert _pump_until(app, lambda: "output=63" in app.tool_output_box.get("1.0", tk.END))
    assert "63" in app._tool_last_results.get("calculator", "")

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

    # Test System Status telemetry is populated from real tools asynchronously
    app.show_view("status")
    assert _pump_until(app, lambda: "disk_total_gb" in app.status_text.get("1.0", tk.END))
    status_dump = app.status_text.get("1.0", tk.END)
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

    # Priority 4: Markdown headings, bold, lists, sub-bullets, blockquotes, inline code, and code blocks render cleanly without raw markers
    sample_md = (
        "### Overview\n"
        "Here is **important** `inline_code` info:\n"
        "- First item\n"
        "\t+ Sub item with ***emphasis***\n"
        "- Second **bold** item\n"
        "> Quoted note here\n"
        "Math: 15 * 4 * 2\n"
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
    assert "Sub item with emphasis" in rendered
    assert "Quoted note here" in rendered
    assert "15 * 4 * 2" in rendered
    assert "x = 42" in rendered
    assert "###" not in rendered
    assert "**important**" not in rendered
    assert "***emphasis***" not in rendered
    assert "\t+" not in rendered
    assert "> Quoted" not in rendered
    assert "```" not in rendered


def test_gui_loading_indicator_planner_validation_and_doc_attach(isolated_gui, tmp_path):
    app = isolated_gui

    # 1. Thinking placeholder appears on prepare and clears cleanly when real chunk arrives
    app._prepare_assistant_bubble()
    assert "Thinking..." in app.chat_display.get("1.0", tk.END)
    app._append_stream_chunk("Real reply")
    app._finish_assistant_stream()
    transcript = app.chat_display.get("1.0", tk.END)
    assert "Thinking..." not in transcript
    assert "Real reply" in transcript

    # 2. Planner empty-goal validation logs clear error without crashing
    app.show_view("planner")
    app.planner_goal_entry.delete(0, tk.END)
    with patch("offlinemind.ui.gui_app.messagebox.showwarning") as mock_warn:
        app._generate_plan_action()
        assert mock_warn.called
    assert "Validation Error" in app.plan_log_box.get("1.0", tk.END)

    # 3. Documents "Ask in Chat" attaches selected document card and switches to chat
    doc = tmp_path / "demo_doc.txt"
    doc.write_text("OfflineMind GUI doc attach test.", encoding="utf-8")
    app.orchestrator.vector_store.add_document(doc)
    app.show_view("documents")
    first_doc_id = app._doc_rows[0]["doc_id"]
    app._select_document_card(first_doc_id)
    app._ask_selected_doc_in_chat()
    assert app._active_view_key == "chat"
    assert app._attached_doc_path == str(doc.resolve())
    assert "demo_doc.txt" in app.attach_lbl.cget("text")


def test_gui_navigation_sequences_repeat_cycling_and_state_persistence(isolated_gui, tmp_path):
    app = isolated_gui
    app.orchestrator.memory_mgr.remember_fact("project_topic", "OfflineMind")
    doc = tmp_path / "nav_doc.txt"
    doc.write_text("Navigation persistence content.", encoding="utf-8")
    app.orchestrator.vector_store.add_document(doc)

    initial_children = len(app.content_area.winfo_children())
    assert initial_children == 8

    sequences = [
        ["chat", "memory", "chat"],
        ["chat", "documents", "planner"],
        ["planner", "tools", "settings"],
        ["settings", "status", "about"],
        ["about", "chat", "documents", "memory"],
    ]
    for seq in sequences:
        for view_key in seq:
            app.show_view(view_key)
            app.update()
            assert app._active_view_key == view_key
            packed_views = [k for k, frame in app._views.items() if frame.winfo_manager() == "pack"]
            assert packed_views == [view_key]
            assert len(app.content_area.winfo_children()) == 8

    # Repeated 5x full cycling across all 8 sections
    all_keys = ["chat", "memory", "documents", "tools", "planner", "status", "settings", "about"]
    for _ in range(5):
        for view_key in all_keys:
            app.show_view(view_key)
            app.update()
            assert [k for k, f in app._views.items() if f.winfo_manager() == "pack"] == [view_key]
    assert len(app.content_area.winfo_children()) == 8

    # Memory and document data preserved cleanly
    app.show_view("memory")
    app.update()
    assert ("project_topic", "OfflineMind") in app._memory_rows

    # Memory delete requires confirmation dialog (rejecting preserves data)
    with patch("offlinemind.ui.gui_app.messagebox.askyesno", return_value=False) as mock_confirm:
        app._forget_memory_key("project_topic")
        assert mock_confirm.called
    assert "project_topic" in app.orchestrator.memory_mgr.get_all_facts()

    app.show_view("documents")
    app.update()
    assert len(app._doc_rows) == 1

    # Single web control badge (no duplicate web_badge label)
    assert not hasattr(app, "web_badge")
    assert hasattr(app, "btn_web_toggle")

    # Window resizing across common desktop resolutions succeeds cleanly
    for geo in ("1280x800", "980x660"):
        app.geometry(geo)
        app.update()


def test_gui_tools_entry_focus_validation_and_planner_learning_non_execution(isolated_gui):
    app = isolated_gui

    # 1. Tools view: selecting text in Entry preserves tool card selection and never executes on card click
    app.show_view("tools")
    assert app._select_tool_by_name("calculator")
    app.tool_arg_entry.focus_set()
    app.tool_arg_entry.delete(0, tk.END)
    app.tool_arg_entry.insert(0, "6 * 7")
    app.tool_arg_entry.selection_range(0, tk.END)
    app.update()
    assert app._tool_last_results.get("calculator") is None
    app._run_selected_tool()
    assert _pump_until(app, lambda: "output=42" in app.tool_output_box.get("1.0", tk.END))

    # Empty path on delete_file must fail cleanly before approval prompt
    assert app._select_tool_by_name("delete_file")
    app.tool_arg_entry.delete(0, tk.END)
    with patch("offlinemind.ui.gui_app.ToolApprovalDialog") as mock_dlg:
        app._run_selected_tool()
        assert _pump_until(app, lambda: "[delete_file] success=False" in app.tool_output_box.get("1.0", tk.END))
        assert not mock_dlg.called

    # 2. Planner view: C++ 7-day learning plan generates 7 Day step cards and refuses automated execution
    app.show_view("planner")
    app.planner_goal_entry.delete(0, tk.END)
    app.planner_goal_entry.insert(0, "Create a plan to learn C++ programming in 7 days.")
    app._generate_plan_action()
    assert _pump_until(app, lambda: app._current_plan is not None and len(app._rendered_plan_cards) == 7)
    titles = [c["title"] for c in app._rendered_plan_cards]
    assert titles[0].startswith("Day 1:")
    assert titles[-1].startswith("Day 7:")
    assert "Study Schedule" in app.plan_mode_lbl.cget("text")

    with patch("offlinemind.ui.gui_app.messagebox.showinfo") as mock_info:
        app._execute_plan_action()
        assert _pump_until(app, lambda: "learning/advisory plan" in app.plan_log_box.get("1.0", tk.END).lower())
        assert mock_info.called
    assert all(c["state"] == "pending" for c in app._rendered_plan_cards)

    # 3. Settings tabs switch cleanly and memory toggle updates real backend state
    app.show_view("settings")
    for tkey in ("general", "model", "web", "memory"):
        app.show_settings_tab(tkey)
        app.update()
        assert app._active_settings_tab == tkey
    app.memory_enabled_var.set(False)
    app._apply_memory_checkbox()
    assert app.orchestrator.memory_mgr.is_enabled is False

    app.show_view("status")
    assert _pump_until(app, lambda: app._status_cards["ollama"][1].cget("text") == "Unavailable")
    assert "Unavailable" in app._status_cards["ollama"][1].cget("text")


def test_gui_tools_inline_request_approve_and_reject(isolated_gui, tmp_path):
    app = isolated_gui
    victim = tmp_path / "inline_tool_target.txt"
    victim.write_text("keep until approved", encoding="utf-8")

    app.show_view("tools")
    assert app._select_tool_by_name("delete_file")
    app.tool_arg_entry.delete(0, tk.END)
    app.tool_arg_entry.insert(0, str(victim))
    app._update_tool_request_preview()
    assert str(victim) in app.tool_target_lbl.cget("text")

    # Request execution stages single-use token without deleting file yet
    app._run_selected_tool()
    assert _pump_until(app, lambda: app._pending_tool_request is not None)
    assert victim.exists()
    assert str(app.btn_tool_approve.cget("state")) == "normal"
    assert str(app.btn_tool_reject.cget("state")) == "normal"

    # Reject preserves file on disk and writes rejection
    app._reject_pending_tool_request()
    assert victim.exists()
    assert app._pending_tool_request is None
    assert "Rejected by user" in app.tool_output_box.get("1.0", tk.END)

    # Second request + Approve deletes exact file using single-use token
    app._run_selected_tool()
    assert _pump_until(app, lambda: app._pending_tool_request is not None)
    app._approve_pending_tool_request()
    assert _pump_until(app, lambda: "[delete_file] success=True" in app.tool_output_box.get("1.0", tk.END))
    assert not victim.exists()


def test_gui_chat_streaming_stop_and_safe_shutdown(isolated_gui):
    app = isolated_gui
    app.show_view("chat")

    # Slow simulated stream so Stop button interrupts cleanly without blocking UI
    def _slow_stream(*_args, **_kwargs):
        for i in range(10):
            yield f"token{i} "
            time.sleep(0.05)

    with patch.object(app.orchestrator, "process_query_stream", side_effect=_slow_stream):
        app.entry_query.insert(0, "Explain Python")
        app._on_send_clicked()
        assert not app.chat_cards_row.winfo_manager()
        assert _pump_until(app, lambda: "token0" in app.chat_display.get("1.0", tk.END))
        app._on_stop_clicked()
        assert _pump_until(app, lambda: not app._is_streaming)

    app._on_new_chat_clicked()
    assert app.chat_cards_row.winfo_manager() == "pack"

    # Trigger background status refresh right before teardown; _on_close fixture must finish without TclError
    app._refresh_status_view()
    app._refresh_settings_models()
