"""Unit tests for Phase 6: Tool Execution and Safety Checks."""

import tempfile
from pathlib import Path
import pytest

from offlinemind.tools.calculator import CalculatorTool
from offlinemind.tools.system_tools import SystemInfoTool
from offlinemind.tools.file_tools import ReadFileTool, WriteFileTool, DeleteFileTool
from offlinemind.tools.manager import ToolManager


def test_calculator_tool_safety():
    calc = CalculatorTool()
    # Basic math
    res = calc.execute("2 + 2 * 10")
    assert res.success is True
    assert res.output == 22

    # Advanced safe functions
    res2 = calc.execute("sqrt(144) + sin(0)")
    assert res2.success is True
    assert res2.output == 12.0

    # Arbitrary code execution blocked
    res_bad = calc.execute("__import__('os').system('dir')")
    assert res_bad.success is False
    assert "error" in res_bad.error.lower()


def test_system_info_tool():
    sys_tool = SystemInfoTool()
    res = sys_tool.execute()
    assert res.success is True
    assert "os" in res.output
    assert "disk_total_gb" in res.output
    assert res.output["disk_total_gb"] > 0


def test_file_tools_and_confirmation():
    with tempfile.TemporaryDirectory() as tmpdir:
        test_file = Path(tmpdir) / "notes.txt"

        writer = WriteFileTool()
        reader = ReadFileTool()
        deleter = DeleteFileTool()

        # Write new file (no overwrite)
        res_write = writer.execute(path=str(test_file), content="Secret offline notes")
        assert res_write.success is True
        assert test_file.exists()

        # Overwrite requires confirmation
        res_overwrite_blocked = writer.execute(path=str(test_file), content="New notes", user_confirmed=False)
        assert res_overwrite_blocked.requires_confirmation is True

        # Overwrite with confirmation
        res_overwrite_ok = writer.execute(path=str(test_file), content="New notes", user_confirmed=True)
        assert res_overwrite_ok.success is True

        # Read
        res_read = reader.execute(path=str(test_file))
        assert res_read.success is True
        assert res_read.output == "New notes"

        # Delete blocked without confirmation
        res_del_blocked = deleter.execute(path=str(test_file), user_confirmed=False)
        assert res_del_blocked.requires_confirmation is True
        assert test_file.exists()

        # Delete permitted with confirmation
        res_del_ok = deleter.execute(path=str(test_file), user_confirmed=True)
        assert res_del_ok.success is True
        assert not test_file.exists()


def test_tool_manager_dispatch():
    with tempfile.TemporaryDirectory() as tmpdir:
        tm = ToolManager(audit_log_path=Path(tmpdir) / "dispatch_audit.jsonl")
        tools = tm.list_tools()
        tool_names = [t["name"] for t in tools]
        assert "calculator" in tool_names
        assert "system_info" in tool_names
        assert "delete_file" in tool_names

        # Unknown tool
        res = tm.execute("magic_wand", {})
        assert res.success is False
        assert "Unknown tool" in res.error

        # Time tool
        res_time = tm.execute("time_tool", {})
        assert res_time.success is True
        assert "local_time" in res_time.output

        # App launcher whitelist enforcement
        res_bad_app = tm.execute("app_launcher", {"app_name": "malicious_virus"})
        assert res_bad_app.success is False
        assert "not in the permitted whitelist" in res_bad_app.error


def test_sensitive_file_paths_blocked():
    with tempfile.TemporaryDirectory() as tmpdir:
        audit_path = Path(tmpdir) / "audit.jsonl"
        tm = ToolManager(audit_log_path=audit_path)
        env_path = Path(tmpdir) / ".env"
        ssh_dir = Path(tmpdir) / ".ssh"
        ssh_dir.mkdir()
        key_path = ssh_dir / "id_rsa"

        res_write_env = tm.execute("write_file", {"path": str(env_path), "content": "API_SECRET=123"})
        assert res_write_env.success is False
        assert "security policy" in res_write_env.error.lower()

        res_read_key = tm.execute("read_file", {"path": str(key_path)})
        assert res_read_key.success is False
        assert "security policy" in res_read_key.error.lower()

        res_del_env = tm.execute("delete_file", {"path": str(env_path)}, approval_token="fake-token")
        assert res_del_env.success is False


def test_strict_token_delete_single_use_and_reject():
    import json

    with tempfile.TemporaryDirectory() as tmpdir:
        audit_path = Path(tmpdir) / "audit.jsonl"
        target = Path(tmpdir) / "victim.txt"
        target.write_text("TOP_SECRET_BODY_DO_NOT_LOG", encoding="utf-8")

        tm = ToolManager(audit_log_path=audit_path)  # defaults strict_tokens=True

        # Direct user_confirmed=True bypass must be blocked
        res_bypass = tm.execute("delete_file", {"path": str(target)}, user_confirmed=True)
        assert res_bypass.success is False
        assert "bypass blocked" in res_bypass.error.lower()
        assert target.exists()

        # Request approval token
        res_req = tm.execute("delete_file", {"path": str(target)})
        assert res_req.requires_confirmation is True
        assert res_req.approval_token
        assert str(target.resolve()) in res_req.confirmation_prompt
        assert res_req.operation_summary["operation"] == "delete"

        # Rejection invalidates token and leaves file intact
        assert tm.reject_approval(res_req.approval_token, reason="User clicked No") is True
        assert target.exists()
        res_reuse_rejected = tm.execute("delete_file", {"path": str(target)}, approval_token=res_req.approval_token)
        assert res_reuse_rejected.success is False

        # Re-request and approve exact path
        res_req2 = tm.execute("delete_file", {"path": str(target)})
        token = res_req2.approval_token
        res_ok = tm.execute("delete_file", {"path": str(target)}, approval_token=token)
        assert res_ok.success is True
        assert not target.exists()

        # Single-use: second use of same token must fail
        other = Path(tmpdir) / "other.txt"
        other.write_text("keep me", encoding="utf-8")
        res_replay = tm.execute("delete_file", {"path": str(other)}, approval_token=token)
        assert res_replay.success is False
        assert other.exists()

        # Verify audit log integrity and absence of token/content secrets
        audit_text = audit_path.read_text(encoding="utf-8")
        assert token not in audit_text
        assert "TOP_SECRET_BODY_DO_NOT_LOG" not in audit_text
        events = [json.loads(line)["event_type"] for line in audit_text.strip().splitlines()]
        assert "APPROVAL_BYPASS_BLOCKED" in events
        assert "APPROVAL_REJECTED" in events
        assert "APPROVAL_GRANTED" in events


def test_strict_token_overwrite_tamper_and_expiration():
    import time

    with tempfile.TemporaryDirectory() as tmpdir:
        audit_path = Path(tmpdir) / "audit.jsonl"
        note = Path(tmpdir) / "report.txt"
        note.write_text("original content", encoding="utf-8")

        tm = ToolManager(audit_log_path=audit_path, approval_ttl_sec=60.0)

        # Overwrite requires confirmation showing exact path
        res_req = tm.execute("write_file", {"path": str(note), "content": "approved update"})
        assert res_req.requires_confirmation is True
        assert str(note.resolve()) in res_req.confirmation_prompt
        assert "approved update" not in res_req.confirmation_prompt

        # Modifying arguments after approval must reject & consume token
        res_tamper = tm.execute(
            "write_file",
            {"path": str(note), "content": "TAMPERED_PAYLOAD_SECRET=xyz"},
            approval_token=res_req.approval_token,
        )
        assert res_tamper.success is False
        assert "changed after approval" in res_tamper.error.lower()
        assert note.read_text(encoding="utf-8") == "original content"

        # Valid fresh approval executes overwrite cleanly
        res_req2 = tm.execute("write_file", {"path": str(note), "content": "approved update"})
        res_ok = tm.execute("write_file", {"path": str(note), "content": "approved update"}, approval_token=res_req2.approval_token)
        assert res_ok.success is True
        assert note.read_text(encoding="utf-8") == "approved update"
        assert "TAMPERED_PAYLOAD_SECRET" not in audit_path.read_text(encoding="utf-8")

        # Expired token must fail
        tm_short = ToolManager(audit_log_path=audit_path, approval_ttl_sec=0.02)
        res_exp_req = tm_short.execute("delete_file", {"path": str(note)})
        time.sleep(0.05)
        res_exp = tm_short.execute("delete_file", {"path": str(note)}, approval_token=res_exp_req.approval_token)
        assert res_exp.success is False
        assert "expired" in res_exp.error.lower()
        assert note.exists()


def test_destructive_operation_fails_closed_when_audit_unwritable():
    with tempfile.TemporaryDirectory() as tmpdir:
        # Directory path cannot be opened as a file -> forces durable audit write failure
        bad_audit_path = Path(tmpdir) / "unwritable_dir"
        bad_audit_path.mkdir()
        target = Path(tmpdir) / "protected_note.txt"
        target.write_text("must survive", encoding="utf-8")

        tm = ToolManager(audit_log_path=bad_audit_path)
        res = tm.execute("delete_file", {"path": str(target)})
        assert res.success is False
        assert res.requires_confirmation is False
        assert "fail-closed" in res.error.lower()
        assert target.exists()


def test_concurrent_single_use_approval_atomic():
    import threading

    with tempfile.TemporaryDirectory() as tmpdir:
        tm = ToolManager(audit_log_path=Path(tmpdir) / "audit.jsonl")
        target = Path(tmpdir) / "race.txt"
        target.write_text("data", encoding="utf-8")

        token = tm.execute("delete_file", {"path": str(target)}).approval_token
        results = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            results.append(tm.execute("delete_file", {"path": str(target)}, approval_token=token))

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        successes = [r for r in results if r.success]
        failures = [r for r in results if not r.success]
        assert len(successes) == 1
        assert len(failures) == 1


def test_tool_manager_validates_arguments_before_approval_and_execution():
    with tempfile.TemporaryDirectory() as tmpdir:
        tm = ToolManager(audit_log_path=Path(tmpdir) / "audit.jsonl")

        # Empty paths must fail immediately without issuing confirmation tokens
        for tool_name in ("read_file", "write_file", "delete_file"):
            args = {"path": "", "content": "x"} if tool_name == "write_file" else {"path": ""}
            res = tm.execute(tool_name, args)
            assert res.success is False
            assert res.requires_confirmation is False
            assert res.error

        # Directory path must be rejected before issuing confirmation tokens
        dir_target = Path(tmpdir) / "subdir"
        dir_target.mkdir()
        for tool_name in ("read_file", "write_file", "delete_file"):
            args = {"path": str(dir_target), "content": "x"} if tool_name == "write_file" else {"path": str(dir_target)}
            res = tm.execute(tool_name, args)
            assert res.success is False
            assert res.requires_confirmation is False
            assert "directory" in res.error.lower()

        # write_file missing content must be rejected cleanly
        res_no_content = tm.execute("write_file", {"path": str(Path(tmpdir) / "a.txt")})
        assert res_no_content.success is False
        assert res_no_content.requires_confirmation is False
        assert "content" in res_no_content.error.lower()

        # calculator empty expression
        res_calc = tm.execute("calculator", {"expression": "   "})
        assert res_calc.success is False
        assert res_calc.requires_confirmation is False
        assert res_calc.error

        # app_launcher empty app_name and nonexistent app
        res_app_empty = tm.execute("app_launcher", {"app_name": ""})
        assert res_app_empty.success is False
        assert res_app_empty.requires_confirmation is False
        assert res_app_empty.error

        res_app_missing = tm.execute("app_launcher", {"app_name": "nonexistent_app_xyz_123"})
        assert res_app_missing.success is False
        assert res_app_missing.requires_confirmation is False
        assert "whitelist" in res_app_missing.error.lower()

