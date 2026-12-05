"""Unit and integration tests for AssistantOrchestrator."""

import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest

from offlinemind.core.orchestrator import AssistantOrchestrator
from offlinemind.llm.model_manager import ModelManager
from offlinemind.web.internet_manager import InternetManager, InternetState
from offlinemind.web.search import MockSearchProvider
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.memory.memory_manager import MemoryManager
from offlinemind.tools.manager import ToolManager


def test_orchestrator_local_query_stream():
    with tempfile.TemporaryDirectory() as tmpdir:
        vec_store = LocalVectorStore(Path(tmpdir) / "rag.db")
        mem_mgr = MemoryManager(Path(tmpdir) / "mem")
        tool_mgr = ToolManager()
        search_prov = MockSearchProvider()
        net_mgr = InternetManager(check_interval=0.1, probe_timeout=0.1)

        # Mock LLM provider
        mock_provider = MagicMock()
        mock_provider.is_available.return_value = True
        mock_provider.stream_generate.return_value = ["Recursion ", "is ", "a ", "method."]

        model_mgr = MagicMock()
        model_mgr.active_provider = mock_provider

        orch = AssistantOrchestrator(
            model_manager=model_mgr,
            internet_manager=net_mgr,
            search_provider=search_prov,
            vector_store=vec_store,
            memory_manager=mem_mgr,
            tool_manager=tool_mgr,
        )

        tokens = list(orch.process_query_stream("Explain recursion"))
        assert "".join(tokens) == "Recursion is a method."
        assert len(mem_mgr.get_conversation_context()) == 2


def test_orchestrator_tool_calculation():
    with tempfile.TemporaryDirectory() as tmpdir:
        mem_mgr = MemoryManager(Path(tmpdir) / "mem")
        orch = AssistantOrchestrator(memory_manager=mem_mgr)

        tokens = list(orch.process_query_stream("calculate 15 * 4 + 10"))
        reply = "".join(tokens)
        assert "70" in reply
        assert "Calculation Result" in reply


def test_orchestrator_remember_command():
    with tempfile.TemporaryDirectory() as tmpdir:
        mem_mgr = MemoryManager(Path(tmpdir) / "mem")
        orch = AssistantOrchestrator(memory_manager=mem_mgr)

        tokens = list(orch.process_query_stream("remember that my dog is named Milo"))
        reply = "".join(tokens)
        assert "committed this to my local long-term memory" in reply
        assert any("Milo" in str(v) for v in mem_mgr.get_all_facts().values())


def test_orchestrator_web_query_when_offline():
    with tempfile.TemporaryDirectory() as tmpdir:
        net_mgr = InternetManager()
        net_mgr.set_force_offline(True)  # Force offline

        # Mock LLM
        mock_provider = MagicMock()
        mock_provider.is_available.return_value = True
        mock_provider.stream_generate.return_value = ["AI ", "is ", "evolving."]

        model_mgr = MagicMock()
        model_mgr.active_provider = mock_provider

        orch = AssistantOrchestrator(
            model_manager=model_mgr,
            internet_manager=net_mgr,
            memory_manager=MemoryManager(Path(tmpdir) / "mem"),
        )

        tokens = list(orch.process_query_stream("What is the latest AI news today?"))
        reply = "".join(tokens)
        # Must clearly indicate offline notice
        assert "Offline Mode Notice" in reply
        assert "cannot verify today's information" in reply


def test_orchestrator_calculator_natural_language_variants(tmp_path):
    orch = AssistantOrchestrator(
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_calc.jsonl"),
        enable_background_harvester=False,
    )
    assert "60" in "".join(orch.process_query_stream("please compute 15 * 4"))
    assert "20.0" in "".join(orch.process_query_stream("evaluate sqrt(144) + 8"))
    assert "10.0" in "".join(orch.process_query_stream("what is (25 + 5) / 3?"))


def test_orchestrator_enforces_strict_tokens_and_confirmation_workflow(tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("original", encoding="utf-8")

    # Even if a caller injects strict_tokens=False, orchestrator upgrades to strict_tokens=True
    permissive_tm = ToolManager(audit_log_path=tmp_path / "audit_orch.jsonl", strict_tokens=False)
    orch = AssistantOrchestrator(
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=permissive_tm,
        enable_background_harvester=False,
    )
    assert orch.tool_mgr.strict_tokens is True

    # 1. Safe write to brand-new file runs without confirmation
    fresh = tmp_path / "fresh.txt"
    res_new = "".join(orch.process_query_stream(f'write "hello world" to file {fresh}'))
    assert "File Saved" in res_new
    assert fresh.read_text(encoding="utf-8") == "hello world"

    # 2. Overwrite existing file without callback -> refused cleanly
    res_ow_nocb = "".join(orch.process_query_stream(f'write "updated" to file {note}'))
    assert "Security / Approval Notice" in res_ow_nocb
    assert note.read_text(encoding="utf-8") == "original"

    # 3. Overwrite with rejecting callback -> refused cleanly
    res_ow_rej = "".join(orch.process_query_stream(f'write "updated" to file {note}', confirmation_callback=lambda _p: False))
    assert "rejected by user" in res_ow_rej.lower()
    assert note.read_text(encoding="utf-8") == "original"

    # 4. Overwrite with approving callback -> succeeds with exact path disclosed
    prompts = []
    res_ow_ok = "".join(
        orch.process_query_stream(
            f'write "updated" to file {note}',
            confirmation_callback=lambda p: (prompts.append(p) or True),
        )
    )
    assert "File Saved" in res_ow_ok
    assert note.read_text(encoding="utf-8") == "updated"
    assert str(note.resolve()) in prompts[0]

    # 5. Delete file without callback vs approved
    res_del_nocb = "".join(orch.process_query_stream(f"delete file {fresh}"))
    assert "Security / Approval Notice" in res_del_nocb
    assert fresh.exists()

    res_del_ok = "".join(orch.process_query_stream(f"delete file {fresh}", confirmation_callback=lambda _p: True))
    assert "File Deleted" in res_del_ok
    assert not fresh.exists()


def test_orchestrator_plan_execution_has_no_simulated_text(tmp_path):
    mock_provider = MagicMock()
    mock_provider.is_available.return_value = False
    model_mgr = MagicMock()
    model_mgr.active_provider = mock_provider

    orch = AssistantOrchestrator(
        model_manager=model_mgr,
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        vector_store=LocalVectorStore(tmp_path / "rag.db"),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_plan.jsonl"),
        enable_background_harvester=False,
    )
    out = "".join(orch.process_query_stream("Build a Python script to organize notes", permit_web=False))
    assert "Starting Controlled Plan Execution" in out
    assert "Completed action" not in out


def test_orchestrator_greeting_fast_path(tmp_path):
    mock_provider = MagicMock()
    model_mgr = MagicMock()
    model_mgr.active_provider = mock_provider

    orch = AssistantOrchestrator(
        model_manager=model_mgr,
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_greet.jsonl"),
        enable_background_harvester=False,
    )
    reply = "".join(orch.process_query_stream("hi"))
    assert "OfflineMind" in reply
    mock_provider.stream_generate.assert_not_called()


<<<<<<< Updated upstream
def test_orchestrator_http_202_graceful_fallback_and_web_toggle(tmp_path):
    from offlinemind.web.search import DuckDuckGoSearchProvider

    mock_provider = MagicMock()
    mock_provider.is_available.return_value = True
    mock_provider.stream_generate.return_value = ["Local ", "answer ", "continues."]
    model_mgr = MagicMock()
    model_mgr.active_provider = mock_provider

    net_mgr = InternetManager(check_interval=0.1, probe_timeout=0.1)
    ddg = DuckDuckGoSearchProvider(max_retries=0, backoff_sec=0.0, cooldown_sec=60.0)

    orch = AssistantOrchestrator(
        model_manager=model_mgr,
        internet_manager=net_mgr,
        search_provider=ddg,
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_web.jsonl"),
        enable_background_harvester=True,
    )
    assert orch.harvester is not None

    with patch.object(net_mgr, "is_online", return_value=True), \
         patch.object(ddg.session, "post", return_value=MagicMock(status_code=202, headers={}, text="")) as mock_post:
        reply = "".join(orch.process_query_stream("What is the latest AI news today?", permit_web=True))
        # Single request (not duplicated by proactive block), clear notice, local LLM continues
        assert mock_post.call_count == 1
        assert "[Web Search Notice]" in reply
        assert "202" in reply
        assert "Local answer continues." in reply

        # :web off disables both orchestrator and harvester cleanly
        orch.set_web_search_enabled(False)
        assert orch.web_search_enabled is False
        assert orch.harvester.enabled is False
        ddg._cooldown_until = 0.0
        _ = "".join(orch.process_query_stream("What is the latest AI news today?", permit_web=False))
        assert mock_post.call_count == 1

    orch.harvester.stop()
    net_mgr.stop()


def test_orchestrator_default_disables_background_harvester(tmp_path):
    orch = AssistantOrchestrator(
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_def.jsonl"),
    )
    assert orch.harvester is None
    orch.net_mgr.stop()


def test_orchestrator_no_unwanted_rag_or_profile_leak_on_general_question(tmp_path):
    vec_store = LocalVectorStore(tmp_path / "rag.db")
    unrelated_doc = tmp_path / "notes.txt"
    unrelated_doc.write_text("Linked data project syllabus notes for semester 4.", encoding="utf-8")
    vec_store.add_document(unrelated_doc)

    mem_mgr = MemoryManager(tmp_path / "mem")
    mem_mgr.remember_fact("user_name", "Alex")
    mem_mgr.remember_fact("note_1", "my presentation is tomorrow")

    captured_prompts = []
    mock_provider = MagicMock()
    mock_provider.is_available.return_value = True

    def _capture_generate(**kwargs):
        captured_prompts.append(kwargs.get("prompt", ""))
        return ["A linked list is a linear data structure of nodes."]

    mock_provider.stream_generate.side_effect = _capture_generate
    model_mgr = MagicMock()
    model_mgr.active_provider = mock_provider

    orch = AssistantOrchestrator(
        model_manager=model_mgr,
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        vector_store=vec_store,
        memory_manager=mem_mgr,
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_rag_gate.jsonl"),
        enable_background_harvester=False,
    )

    reply = "".join(orch.process_query_stream("What is a linked list?", permit_web=False))
    assert "Document Context" not in reply
    assert len(captured_prompts) == 1
    assert "LOCAL DOCUMENT CONTEXT" not in captured_prompts[0]
    assert "USER PROFILE FACTS" not in captured_prompts[0]
    assert "Alex" not in captured_prompts[0]
    orch.net_mgr.stop()


def test_orchestrator_attached_doc_summary_and_empty_identity_honesty(tmp_path):
    vec_store = LocalVectorStore(tmp_path / "rag2.db")
    doc_path = tmp_path / "brief.txt"
    doc_path.write_text(
        "Project OfflineMind runs locally with Ollama, SQLite RAG vectors, and strict single-use tool tokens.",
        encoding="utf-8",
    )

    mem_mgr = MemoryManager(tmp_path / "mem")
    captured_prompts = []
    mock_provider = MagicMock()
    mock_provider.is_available.return_value = True

    def _capture_generate(**kwargs):
        captured_prompts.append(kwargs.get("prompt", ""))
        return ["Summary response."]

    mock_provider.stream_generate.side_effect = _capture_generate
    model_mgr = MagicMock()
    model_mgr.active_provider = mock_provider

    orch = AssistantOrchestrator(
        model_manager=model_mgr,
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        vector_store=vec_store,
        memory_manager=mem_mgr,
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_doc.jsonl"),
        enable_background_harvester=False,
    )

    # 1. Asking "Who am I?" with empty memory passes explicit honest instruction
    _ = "".join(orch.process_query_stream("Who am I?", permit_web=False))
    assert "SAVED USER MEMORY: None recorded yet." in captured_prompts[-1]

    # 2. Asking to summarize attached doc with NO file attached gives honest notice without LLM fabrication
    no_att_reply = "".join(orch.process_query_stream("Summarize my attached document.", permit_web=False))
    assert "No document is currently attached" in no_att_reply

    # 3. Attaching a file ingests and injects its chunks cleanly
    att_reply = "".join(
        orch.process_query_stream("Summarize my attached document.", permit_web=False, attached_doc_path=str(doc_path))
    )
    assert "LOCAL DOCUMENT CONTEXT" in captured_prompts[-1]
    assert "SQLite RAG vectors" in captured_prompts[-1]
    assert "brief.txt" in att_reply
    orch.net_mgr.stop()
=======
def test_orchestrator_calculator_extended_nl_phrases_and_errors(tmp_path):
    orch = AssistantOrchestrator(
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_math2.jsonl"),
        enable_background_harvester=False,
    )
    assert "12.0" in "".join(orch.process_query_stream("can you compute sqrt(144) for me?"))
    assert "60" in "".join(orch.process_query_stream("please compute 15 * 4 please"))
    err_reply = "".join(orch.process_query_stream("calculate 10 / 0"))
    assert "Calculation Error" in err_reply


def test_orchestrator_expired_and_callback_exception_stop_execution(tmp_path):
    import time

    victim = tmp_path / "protected.txt"
    victim.write_text("do not lose", encoding="utf-8")

    # 1. Expired single-use token stops execution cleanly
    tm_exp = ToolManager(audit_log_path=tmp_path / "audit_exp.jsonl", approval_ttl_sec=0.01)
    orch_exp = AssistantOrchestrator(
        internet_manager=InternetManager(check_interval=0.1, probe_timeout=0.1),
        memory_manager=MemoryManager(tmp_path / "mem1"),
        tool_manager=tm_exp,
        enable_background_harvester=False,
    )

    def _delayed_approve(_prompt):
        time.sleep(0.05)
        return True

    exp_reply = "".join(orch_exp.process_query_stream(f"delete file {victim}", confirmation_callback=_delayed_approve))
    assert "expired" in exp_reply.lower()
    assert victim.exists()

    # 2. Exception in confirmation_callback fails closed and cancels pending token
    def _boom(_prompt):
        raise RuntimeError("UI approval dialog crashed")

    cb_err_reply = "".join(orch_exp.process_query_stream(f'write "bad" to file {victim}', confirmation_callback=_boom))
    assert "callback failed" in cb_err_reply.lower()
    assert victim.read_text(encoding="utf-8") == "do not lose"


def test_orchestrator_error_resilience_without_crash(tmp_path):
    mock_provider = MagicMock()
    mock_provider.is_available.return_value = True
    mock_provider.stream_generate.side_effect = RuntimeError("Ollama socket dropped")
    model_mgr = MagicMock()
    model_mgr.active_provider = mock_provider

    bad_vs = MagicMock()
    bad_vs.search_ranked.side_effect = RuntimeError("Vector DB locked")
    bad_ke = MagicMock()
    bad_ke.search.side_effect = RuntimeError("SQLite error")
    bad_search = MagicMock()
    bad_search.search.side_effect = RuntimeError("Network error")

    net_mgr = InternetManager(check_interval=0.1, probe_timeout=0.1)
    orch = AssistantOrchestrator(
        model_manager=model_mgr,
        internet_manager=net_mgr,
        search_provider=bad_search,
        vector_store=bad_vs,
        memory_manager=MemoryManager(tmp_path / "mem"),
        tool_manager=ToolManager(audit_log_path=tmp_path / "audit_err.jsonl"),
        knowledge_engine=bad_ke,
        web_search_enabled=True,
        enable_background_harvester=False,
    )

    with patch.object(net_mgr, "is_online", return_value=True):
        reply = "".join(orch.process_query_stream("Check my attached document for latest AI news today"))
    assert "Model connection error" in reply
    assert len(orch.memory_mgr.get_conversation_context()) == 2
    net_mgr.stop()
>>>>>>> Stashed changes
