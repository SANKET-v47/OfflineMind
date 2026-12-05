"""Tests for the OfflineMind CLI commands."""

import argparse
from io import StringIO
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import pytest

from offlinemind.ui.cli import cmd_status, cmd_query, cmd_add_fact, cmd_history, cmd_sync
from offlinemind.db.connection import DatabaseManager
from offlinemind.core.knowledge_engine import KnowledgeEngine


@pytest.fixture
def cli_test_env(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "cli_test.db"
        backup_dir = Path(tmpdir) / "backups"
        monkeypatch.setenv("OFFLINEMIND_DATA_DIR", str(Path(tmpdir)))
        monkeypatch.setenv("OFFLINEMIND_DB_PATH", str(db_path))
        monkeypatch.setenv("OFFLINEMIND_BACKUP_DIR", str(backup_dir))

        db = DatabaseManager(db_path)
        ke = KnowledgeEngine(db)
        ke.add_fact("College", "name", "Springfield Tech", "Handbook", 50)
        yield db, ke
        db.close()


def test_cli_status(cli_test_env):
    output = StringIO()
    with patch("sys.stdout", output):
        cmd_status(None)
    text = output.getvalue()
    assert "OfflineMind System Status" in text
    assert "Active Facts Stored" in text


def test_cli_query(cli_test_env):
    output = StringIO()
    args = argparse.Namespace(query="What is my college name?", provenance=True)
    with patch("sys.stdout", output):
        cmd_query(args)
    text = output.getvalue()
    assert "Springfield Tech" in text
    assert "Provenance:" in text


def test_cli_add_fact(cli_test_env):
    args = argparse.Namespace(
        entity="Department",
        attribute="head",
        value="Dr. Clark",
        source="Catalog",
        priority=60,
        category="academic",
    )
    cmd_add_fact(args)
    from offlinemind.ui.cli import init_system
    check_db, _, current_ke, check_mon, _, _ = init_system()
    try:
        f = current_ke.get_fact("Department", "head")
        assert f is not None
        assert f.value == "Dr. Clark"
    finally:
        check_mon.stop()
        check_db.close()


def test_cli_history(cli_test_env):
    output = StringIO()
    args = argparse.Namespace(entity="College", attribute="name")
    with patch("sys.stdout", output):
        cmd_history(args)
    text = output.getvalue()
    assert "Audit History Trail" in text
    assert "Springfield Tech" in text


def test_interactive_repl_commands(cli_test_env):
    from offlinemind.ui.cli import interactive_repl

    user_inputs = iter([":web off", ":help", ":clear", ":memory", ":docs", ":quit"])
    output = StringIO()

    with patch("builtins.input", side_effect=lambda prompt="": next(user_inputs)), \
         patch("sys.stdout", output):
        interactive_repl()

    out_text = output.getvalue()
    assert "Web intelligence disabled" in out_text
    assert "Available commands" in out_text
    assert "Conversation context cleared" in out_text
    assert "Goodbye!" in out_text


def test_cli_confirm_action_inputs_and_errors():
    from offlinemind.ui.cli import _cli_confirm_action

    # Only 'y' / 'yes' approves
    for positive in ("y", "Y", "yes", " YES "):
        buf = StringIO()
        with patch("builtins.input", return_value=positive), patch("sys.stdout", buf):
            assert _cli_confirm_action("PERMANENTLY delete '/tmp/demo.txt'") is True
        assert "[SECURITY APPROVAL REQUIRED]" in buf.getvalue()
        assert "/tmp/demo.txt" in buf.getvalue()

    # Rejection, invalid strings, and blank Enter ('[y/N]' default) all deny
    for negative in ("n", "N", "no", "maybe", "", "   "):
        with patch("builtins.input", return_value=negative), patch("sys.stdout", StringIO()):
            assert _cli_confirm_action("Overwrite '/tmp/demo.txt'") is False

    # Missing/closed input (EOFError / KeyboardInterrupt) safely denies
    for exc in (EOFError(), KeyboardInterrupt()):
        with patch("builtins.input", side_effect=exc), patch("sys.stdout", StringIO()):
            assert _cli_confirm_action("PERMANENTLY delete '/tmp/demo.txt'") is False


def test_cli_confirmation_orchestrator_workflow_and_repl(cli_test_env, tmp_path):
    from offlinemind.core.orchestrator import AssistantOrchestrator
    from offlinemind.memory.memory_manager import MemoryManager
    from offlinemind.tools.manager import ToolManager
    from offlinemind.web.internet_manager import InternetManager
    from offlinemind.ui.cli import _cli_confirm_action, interactive_repl

    note = tmp_path / "cli_note.txt"
    note.write_text("keep safe", encoding="utf-8")

    orch = AssistantOrchestrator(
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "cli_audit.jsonl"),
        enable_background_harvester=False,
        confirmation_callback=_cli_confirm_action,
    )
    assert orch.tool_mgr.strict_tokens is True

    # 1. Rejection ('n') & missing input ('') & EOFError keep file intact
    for bad_input in ("n", "", EOFError()):
        out = StringIO()
        seen_prompts = []

        def _deny_input(p="", val=bad_input):
            seen_prompts.append(p)
            if isinstance(val, Exception):
                raise val
            return val

        with patch("builtins.input", side_effect=_deny_input), patch("sys.stdout", out):
            reply = "".join(orch.process_query_stream(f"delete file {note}"))
        assert "rejected by user" in reply.lower()
        assert str(note.resolve()) in out.getvalue()
        assert any("[y/N]" in p for p in seen_prompts)
        assert note.exists()

    # 2. Unexpected callback exception safely aborts without deletion
    def _broken_callback(_prompt: str) -> bool:
        raise RuntimeError("broken input stream")

    reply_err = "".join(
        orch.process_query_stream(f"delete file {note}", confirmation_callback=_broken_callback)
    )
    assert "callback failed" in reply_err.lower()
    assert note.exists()

    # 3. Interactive REPL rejects on 'n' and executes exact delete on 'y'
    repl_inputs = iter([f"delete file {note}", "n", f"delete file {note}", "y", ":quit"])
    repl_prompts = []
    repl_out = StringIO()

    def _fake_input(prompt=""):
        repl_prompts.append(prompt)
        return next(repl_inputs)

    with patch("builtins.input", side_effect=_fake_input), patch("sys.stdout", repl_out):
        interactive_repl()

    rendered = repl_out.getvalue()
    assert str(note.resolve()) in rendered
    assert any("[y/N]" in p for p in repl_prompts)
    assert not note.exists()
    orch.net_mgr.stop()

