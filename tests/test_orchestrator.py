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


def test_orchestrator_rag_privacy_and_grounding():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        vec_store = LocalVectorStore(tmp / "rag.db")
        mem_mgr = MemoryManager(tmp / "mem")
        mem_mgr.remember_fact("bank_pin_hint", "1999 birth year")
        mem_mgr.remember_fact("note_1", "First note")
        mem_mgr.remember_fact("note_2", "Second note")
        mem_mgr.forget_fact("note_1")

        doc = tmp / "apollo.txt"
        doc.write_text("Project Apollo-X uses ChronoCore v4.2 scheduler.", encoding="utf-8")

        captured = []
        mock_provider = MagicMock()
        mock_provider.is_available.return_value = True
        mock_provider.stream_generate.side_effect = lambda prompt, **kw: captured.append(prompt) or iter(["Answer."])

        model_mgr = MagicMock()
        model_mgr.active_provider = mock_provider

        net_mgr = InternetManager()
        net_mgr.set_force_offline(True)

        orch = AssistantOrchestrator(
            model_manager=model_mgr,
            internet_manager=net_mgr,
            vector_store=vec_store,
            memory_manager=mem_mgr,
            enable_background_harvester=False,
        )

        # 1. Explicit remember command must not collide with note_2
        list(orch.process_query_stream("remember that I use Rust", permit_web=False))
        facts = mem_mgr.get_all_facts()
        assert facts["note_2"] == "Second note"
        assert facts["note_3"] == "I use Rust"

        # 2. Unrelated query must NOT leak private bank_pin_hint
        list(orch.process_query_stream("What is recursion in Python?", permit_web=False))
        assert "bank_pin_hint" not in captured[-1]
        assert "1999 birth year" not in captured[-1]

        # 3. Attached doc path is ingested & used for relevant query, and signals not-found on unrelated doc query
        out_hit = "".join(orch.process_query_stream("What scheduler does Apollo-X use?", permit_web=False, attached_doc_path=str(doc)))
        assert "ChronoCore v4.2" in captured[-1]
        assert "apollo.txt" in out_hit

        out_miss = "".join(orch.process_query_stream("What is the capital of Mars in the document?", permit_web=False, attached_doc_path=str(doc)))
        assert "do not contain this information" in captured[-1]
        assert "apollo.txt" not in out_miss
