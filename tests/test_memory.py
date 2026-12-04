"""Unit tests for Phase 5: Structured Memory System."""

import tempfile
from pathlib import Path
import pytest
from offlinemind.memory.memory_manager import MemoryManager


def test_short_term_memory():
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir, max_short_term_turns=3)
        mm.add_turn("user", "Hello")
        mm.add_turn("assistant", "Hi there!")

        ctx = mm.get_conversation_context()
        assert len(ctx) == 2
        assert ctx[0]["role"] == "user"
        assert ctx[1]["content"] == "Hi there!"

        # Clear short term
        mm.clear_short_term()
        assert len(mm.get_conversation_context()) == 0


def test_long_term_facts_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir)
        mm.remember_fact("user_name", "Sanket")
        mm.remember_fact("favorite_language", "Python")

        assert mm.get_all_facts()["user_name"] == "Sanket"

        # Re-instantiate from same directory to verify persistence
        mm2 = MemoryManager(memory_dir=tmpdir)
        assert mm2.get_all_facts()["user_name"] == "Sanket"
        assert mm2.get_all_facts()["favorite_language"] == "Python"

        # Forget fact
        assert mm2.forget_fact("favorite_language") is True
        assert "favorite_language" not in mm2.get_all_facts()


def test_memory_export_and_import():
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir)
        mm.remember_fact("topic", "AI Systems")
        export_file = Path(tmpdir) / "backup_memory.json"
        mm.export_memory(export_file)
        assert export_file.exists()

        # Wipe and import back
        mm.clear_all_memory()
        assert len(mm.get_all_facts()) == 0

        mm.import_memory(export_file)
        assert mm.get_all_facts()["topic"] == "AI Systems"


def test_memory_classification_and_relevance():
    from offlinemind.memory.memory_manager import MemoryImportance

    # Prompt example 1: "My favorite programming language is Python." -> potentially useful long-term memory
    imp, key, val = MemoryManager.classify_statement("My favorite programming language is Python")
    assert imp == MemoryImportance.USEFUL
    assert key == "favorite_programming_language"
    assert val == "Python"

    # Prompt example 2: "What is 25 * 5?" -> should not become permanent memory
    imp_temp, _, _ = MemoryManager.classify_statement("What is 25 * 5?")
    assert imp_temp == MemoryImportance.TEMPORARY

    # Relevance retrieval test
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir)
        mm.remember_fact("favorite_programming_language", "Python")
        mm.remember_fact("car_model", "Honda Civic")

        # Query about programming should retrieve Python, NOT Honda Civic
        relevant = mm.get_relevant_memories("What programming language do I prefer?")
        assert len(relevant) >= 1
        assert any("Python" in r for r in relevant)
        assert not any("Honda" in r for r in relevant)


def test_memory_constraint_keys_and_stopword_filtering():
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir)
        c1 = "Always use Python type hints!"
        c2 = "Never use global state names!"
        assert len(c1) == len(c2)

        res1 = mm.auto_ingest_if_worthy(c1)
        res2 = mm.auto_ingest_if_worthy(c2)
        assert res1 is not None and res2 is not None
        assert res1[1] != res2[1]
        assert len(mm.get_all_facts()) == 2

        # Stopword-only overlap ("I", "a") should not falsely match unrelated memory
        mm.remember_fact("car_model", "I drive a Honda Civic")
        relevant = mm.get_relevant_memories("How do I write a test?")
        assert not any("Honda" in r for r in relevant)


def test_episodic_sessions_and_controls():
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir)
        mm.add_turn("user", "First question")
        s1 = mm.save_session("Session One")
        mm.add_turn("user", "Second question")
        s2 = mm.save_session("Session Two")

        assert s1 != s2
        sessions = mm.list_saved_sessions()
        assert len(sessions) == 2

        mm.remember_fact("  padded_key  ", "value")
        assert mm.forget_fact("padded_key") is True

        mm.is_enabled = False
        mm.add_turn("user", "Should be ignored")
        assert mm.get_conversation_context() == []
