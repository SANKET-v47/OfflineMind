"""Smoke and integration tests for OfflineMind Desktop GUI (coordinated by Member 5)."""

from __future__ import annotations
import time
import tkinter as tk
from unittest.mock import MagicMock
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

    # Avoid real network probes or Ollama HTTP calls during GUI smoke tests
    mock_provider = MagicMock()
    mock_provider.is_available.return_value = False
    mock_provider.model_name = "llama3.2:3b"
    mock_mgr = MagicMock()
    mock_mgr.active_provider = mock_provider

    monkeypatch.setattr(gui_mod.LLMService, "is_ollama_available", lambda self: False)
    monkeypatch.setattr(gui_mod, "LLMService", lambda: MagicMock(model="llama3.2:3b", model_mgr=mock_mgr, is_ollama_available=lambda: False))

    app = gui_mod.OfflineMindGUI()
    app.withdraw()
    app.update()
    yield app

    try:
        app.monitor.stop()
    except Exception:
        pass
    try:
        app.orchestrator.net_mgr.stop()
    except Exception:
        pass
    if getattr(app.orchestrator, "harvester", None):
        try:
            app.orchestrator.harvester.stop()
        except Exception:
            pass
    try:
        app.destroy()
    except Exception:
        pass


def _pump_until(app, predicate, timeout_sec: float = 3.0) -> bool:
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


def test_gui_startup_toggles_and_modals(isolated_gui):
    app = isolated_gui

    assert app.chat_display is not None
    welcome_text = app.chat_display.get("1.0", tk.END)
    assert "OfflineMind" in welcome_text

    # Toggle web off & back on
    assert app.web_enabled_var.get() is True
    app._on_toggle_web_clicked()
    assert app.web_enabled_var.get() is False
    assert app.orchestrator.web_search_enabled is False
    app._on_toggle_web_clicked()
    assert app.web_enabled_var.get() is True

    # Toggle simulated offline
    app._on_toggle_offline_clicked()
    assert app.monitor.is_simulated_offline() is True
    assert app.orchestrator.net_mgr.is_force_offline() is True

    # Verify Memory, Documents, and History modals open and destroy cleanly
    for opener in (app._show_memory_window, app._show_documents_window, app._show_history_window):
        before = set(app.winfo_children())
        opener()
        app.update()
        after = [w for w in app.winfo_children() if w not in before]
        assert len(after) == 1
        after[0].destroy()
        app.update()


def test_gui_greeting_calculator_and_blocked_delete(isolated_gui, tmp_path):
    app = isolated_gui

    # 1. Greeting fast-path through GUI input
    app.entry_query.insert(0, "hi")
    app._on_send_clicked()
    assert _pump_until(app, lambda: "How can I help you today?" in app.chat_display.get("1.0", tk.END))

    # 2. Natural-language math calculation through GUI input
    app.entry_query.insert(0, "please compute 15 * 4")
    app._on_send_clicked()
    assert _pump_until(app, lambda: "60" in app.chat_display.get("1.0", tk.END))

    # 3. Dangerous deletion must safely refuse while Member 4 GUI confirmation callback is absent
    victim = tmp_path / "gui_protected.txt"
    victim.write_text("keep", encoding="utf-8")
    app.entry_query.insert(0, f"delete file {victim}")
    app._on_send_clicked()
    assert _pump_until(app, lambda: "Security / Approval Notice" in app.chat_display.get("1.0", tk.END))
    assert victim.exists()
