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


def test_memory_ignores_questions_and_handles_corrupted_json(tmp_path):
    from offlinemind.memory.memory_manager import MemoryImportance

    for q in ("Why do I use Python?", "Do I prefer dark mode?", "Can I use a linked list?"):
        imp, key, val = MemoryManager.classify_statement(q)
        assert imp == MemoryImportance.TEMPORARY
        assert key is None and val is None

    # Corrupted JSON and non-dict JSON must load safely as empty dict
    mem_dir = tmp_path / "corrupt_mem"
    mem_dir.mkdir(parents=True, exist_ok=True)
    profile = mem_dir / "user_profile.json"
    profile.write_text("{broken json", encoding="utf-8")
    mm_bad = MemoryManager(memory_dir=mem_dir)
    assert mm_bad.get_all_facts() == {}

    profile.write_text('["not", "a", "dict"]', encoding="utf-8")
    mm_list = MemoryManager(memory_dir=mem_dir)
    assert mm_list.get_all_facts() == {}
