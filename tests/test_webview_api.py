"""Integration tests for the OfflineMind PyWebView Nebula API bridge."""

from __future__ import annotations
import base64
from pathlib import Path
import threading
import time
from unittest.mock import MagicMock
import pytest

from offlinemind.ui.webview_api import OfflineMindWebAPI


def _wait_for(predicate, timeout_sec: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.025)
    return bool(predicate())


def _make_mock_llm(reply_chunks=None):
    chunks = list(reply_chunks or ["Hello ", "from ", "Nebula!"])
    captured_prompts = []

    class _Provider:
        model_name = "llama3.2:3b"

        def is_available(self):
            return True

        def list_models(self):
            return ["llama3.2:3b", "llama3.2:1b"]

        def stream_generate(self, prompt, **kwargs):
            captured_prompts.append(prompt)
            for c in chunks:
                yield c
                time.sleep(0.01)

    mgr = MagicMock()
    mgr.active_provider = _Provider()
    mgr.active_model = "llama3.2:3b"
    mgr.get_status.return_value = {
        "provider": "ollama",
        "configured_model": "llama3.2:3b",
        "is_available": True,
        "installed_models": ["llama3.2:3b", "llama3.2:1b"],
    }
    mgr.validate_and_switch_model.side_effect = (
        lambda m: (True, f"Switched to {m}") if m in ("llama3.2:3b", "llama3.2:1b") else (False, f"Model '{m}' not installed.")
    )

    svc = MagicMock()
    svc.model = "llama3.2:3b"
    svc.model_mgr = mgr
    svc.is_ollama_available.return_value = True
    return svc, captured_prompts


def test_webview_api_surface_restricted_and_no_dangerous_endpoints(tmp_path):
    svc, _ = _make_mock_llm()
    api = OfflineMindWebAPI(
        db_path=tmp_path / "app.db",
        backup_dir=tmp_path / "backups",
        data_dir=tmp_path,
        seed_path=tmp_path / "noseed.json",
        llm_service=svc,
        enable_status_poller=False,
    )
    try:
        public_attrs = [name for name in dir(api) if not name.startswith("_")]
        for forbidden in ("eval", "exec", "shell", "run_shell", "run_python", "db", "orchestrator", "tool_mgr"):
            assert forbidden not in public_attrs
        ping_res = api.ping()
        assert ping_res["ok"] is True
        assert ping_res["status"]["active_model"] == "llama3.2:3b"
    finally:
        api._shutdown()


def test_webview_api_chat_streaming_stop_and_rag(tmp_path):
    events = []
    slow_chunks = [f"tok{i} " for i in range(12)]
    svc, captured_prompts = _make_mock_llm(slow_chunks)
    api = OfflineMindWebAPI(
        db_path=tmp_path / "chat.db",
        backup_dir=tmp_path / "backups",
        data_dir=tmp_path,
        seed_path=tmp_path / "noseed.json",
        llm_service=svc,
        event_listener=lambda ev, data: events.append((ev, data)),
        enable_status_poller=False,
    )
    try:
        # 1. Start stream then stop mid-stream
        send_res = api.send_message("Explain Python briefly")
        assert send_res["ok"] is True
        assert _wait_for(lambda: any(e[0] == "chat_chunk" for e in events))
        api.stop_generation()
        assert _wait_for(lambda: any(e[0] == "chat_complete" for e in events))
        comp = next(d for ev, d in events if ev == "chat_complete")
        assert comp["stopped"] is True

        # 2. Upload document via drag-and-drop base64 bytes + attach + query RAG
        events.clear()
        payload_b64 = base64.b64encode(b"Project Nebula uses SQLite blake2b RAG vectors for offline retrieval.").decode("ascii")
        up_res = api.upload_document_content("nebula_notes.txt", payload_b64)
        assert up_res["ok"] is True
        assert _wait_for(lambda: any(e[0] == "document_indexed" for e in events))

        docs = api.list_documents()
        assert docs["count"] == 1
        doc_id = docs["documents"][0]["doc_id"]

        search_res = api.query_document("blake2b RAG vectors")
        assert search_res["ok"] is True
        assert len(search_res["hits"]) >= 1
        assert search_res["hits"][0]["doc_name"] == "nebula_notes.txt"

        att = api.set_attached_document(doc_id)
        assert att["ok"] is True

        events.clear()
        rag_send = api.send_message("Summarize my attached document.")
        assert rag_send["ok"] is True
        assert _wait_for(lambda: any(e[0] == "chat_complete" for e in events))
        assert captured_prompts
        assert "SQLite blake2b RAG vectors" in captured_prompts[-1]

        # Reject invalid extension upload cleanly
        bad_up = api.upload_document_content("evil.exe", base64.b64encode(b"MZ").decode("ascii"))
        assert bad_up["ok"] is False
        assert "Unsupported" in bad_up["error"]
    finally:
        api._shutdown()


def test_webview_api_memory_and_settings_persist_across_restart(tmp_path):
    svc1, _ = _make_mock_llm()
    api1 = OfflineMindWebAPI(
        db_path=tmp_path / "persist.db",
        backup_dir=tmp_path / "backups",
        data_dir=tmp_path,
        seed_path=tmp_path / "noseed.json",
        llm_service=svc1,
        enable_status_poller=False,
    )
    try:
        assert api1.create_memory("favorite_language", "Python")["ok"] is True
        assert api1.update_memory("favorite_language", "Python & C++")["ok"] is True
        upd = api1.update_settings({"web_search_enabled": False, "simulated_offline": True})
        assert upd["ok"] is True
        assert api1.switch_model("llama3.2:1b")["ok"] is True
        assert api1.create_backup()["ok"] is True
    finally:
        api1._shutdown()

    # Fresh instance simulates desktop app restart
    svc2, _ = _make_mock_llm()
    api2 = OfflineMindWebAPI(
        db_path=tmp_path / "persist.db",
        backup_dir=tmp_path / "backups",
        data_dir=tmp_path,
        seed_path=tmp_path / "noseed.json",
        llm_service=svc2,
        enable_status_poller=False,
    )
    try:
        mems = api2.get_memories()
        assert mems["ok"] is True
        assert any(it["key"] == "favorite_language" and it["value"] == "Python & C++" for it in mems["items"])

        st = api2.get_settings()
        assert st["settings"]["web_search_enabled"] is False
        assert st["settings"]["simulated_offline"] is True
        assert st["settings"]["selected_model"] == "llama3.2:1b"
        assert any("manual_nebula" in b for b in st["backups"])

        assert api2.delete_memory("favorite_language")["ok"] is True
        assert api2.get_memories()["total"] == 0
    finally:
        api2._shutdown()


def test_webview_api_tools_security_and_planner_workflows(tmp_path):
    events = []
    svc, _ = _make_mock_llm()
    api = OfflineMindWebAPI(
        db_path=tmp_path / "tools.db",
        backup_dir=tmp_path / "backups",
        data_dir=tmp_path,
        seed_path=tmp_path / "noseed.json",
        llm_service=svc,
        event_listener=lambda ev, data: events.append((ev, data)),
        enable_status_poller=False,
    )
    try:
        # 1. Safe tool & invalid input
        calc_ok = api.execute_tool("calculator", {"expression": "18 * 3"})
        assert calc_ok["ok"] is True and calc_ok["output"] == 54
        calc_bad = api.execute_tool("calculator", {"expression": ""})
        assert calc_bad["ok"] is True and calc_bad["success"] is False

        # 2. Protected delete_file requires token, reject preserves, approve deletes, reuse rejected
        target = tmp_path / "protected.txt"
        target.write_text("important", encoding="utf-8")

        req1 = api.execute_tool("delete_file", {"path": str(target)})
        assert req1["ok"] is True and req1["requires_confirmation"] is True
        tok1 = req1["approval_token"]
        assert api.reject_tool(tok1, reason="Test reject")["success"] is False
        assert target.exists()

        req2 = api.execute_tool("delete_file", {"path": str(target)})
        tok2 = req2["approval_token"]
        assert api.approve_tool(tok2)["success"] is True
        assert not target.exists()
        assert api.approve_tool(tok2)["ok"] is False  # single-use token cannot be replayed

        # 3. Planner: empty goal validation & C++ 7-day learning non-execution
        assert api.generate_plan("")["ok"] is False
        assert api.generate_plan("Create a plan to learn C++ programming in 7 days.")["ok"] is True
        assert _wait_for(lambda: any(e[0] == "planner_updated" and not e[1].get("busy") for e in events))
        plan_state = api.get_plan()["plan"]
        assert plan_state["is_executable"] is False
        assert len(plan_state["steps"]) == 7

        events.clear()
        api.execute_plan("Create a plan to learn C++ programming in 7 days.")
        assert _wait_for(lambda: any(e[0] == "planner_updated" and not e[1].get("busy") for e in events))
        assert all(s["state"] == "pending" for s in api.get_plan()["plan"]["steps"])

        # 4. System status & About metadata
        sys_st = api.get_system_status()
        assert sys_st["ok"] is True
        assert sys_st["knowledge"]["strict_tokens"] is True
        about = api.get_about_info()
        assert about["ok"] is True
        assert len(about["features"]) == 9
    finally:
        api._shutdown()
