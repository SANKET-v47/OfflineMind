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

    # Greeting + identity should still extract identity cleanly without trailing clauses
    imp_hi, key_hi, val_hi = MemoryManager.classify_statement("Hello, my name is Sanket and I love AI")
    assert imp_hi == MemoryImportance.IMPORTANT
    assert key_hi == "user_name"
    assert val_hi == "Sanket"

    # Relevance retrieval test (including synonym and substring support)
    with tempfile.TemporaryDirectory() as tmpdir:
        mm = MemoryManager(memory_dir=tmpdir)
        mm.remember_fact("favorite_programming_language", "Python")
        mm.remember_fact("college_name", "IIT Bombay")
        mm.remember_fact("project_stack", "FastAPI and SQLite")
        mm.remember_fact("car_model", "Honda Civic")

        relevant = mm.get_relevant_memories("What programming language do I prefer?")
        assert len(relevant) >= 1
        assert any("Python" in r for r in relevant)
        assert not any("Honda" in r for r in relevant)

        assert any("IIT Bombay" in r for r in mm.get_relevant_memories("Which university do I attend?"))
        assert any("SQLite" in r for r in mm.get_relevant_memories("What SQL stack do I use?"))


def test_memory_validation_corruption_and_episodic_lifecycle():
    with tempfile.TemporaryDirectory() as tmpdir:
        mem_dir = Path(tmpdir) / "mem"
        mem_dir.mkdir(parents=True)
        # Wrong-type JSON should recover cleanly to empty dict
        (mem_dir / "user_profile.json").write_text('["not", "a", "dict"]', encoding="utf-8")
        mm = MemoryManager(memory_dir=mem_dir)
        assert mm.get_all_facts() == {}
        assert mm.get_relevant_memories("anything") == []

        # Empty keys/values rejected; non-serializable value doesn't pollute RAM
        with pytest.raises(ValueError):
            mm.remember_fact("   ", "val")
        with pytest.raises(ValueError):
            mm.remember_fact("valid_key", "   ")
        with pytest.raises(TypeError):
            mm.remember_fact("bad_obj", object())
        assert "bad_obj" not in mm.get_all_facts()

        # Empty turns ignored; whitespace-padded forget_fact works
        mm.add_turn("", "hi")
        mm.add_turn("user", "   ")
        assert mm.get_conversation_context() == []

        mm.remember_fact("spaced_key", "value1")
        assert mm.update_fact("spaced_key", "value2") is True
        assert mm.get_all_facts()["spaced_key"] == "value2"
        assert mm.forget_fact("spaced_key ") is True

        # Episodic rapid saves don't collide, can be restored, searched, exported, and imported
        mm.add_turn("user", "Let's discuss neural networks.")
        mm.add_turn("assistant", "Sure, backpropagation is key.")
        s1 = mm.save_session("Session One")
        mm.add_turn("user", "Now let's discuss SQLite.")
        s2 = mm.save_session("Session Two")
        assert s1 != s2
        assert len(mm.list_saved_sessions()) == 2
        assert len(mm.search_sessions("backpropagation")) >= 1

        export_file = Path(tmpdir) / "full_export.json"
        mm.export_memory(export_file)

        mm.clear_all_memory()
        assert mm.list_saved_sessions() == []

        mm.import_memory(export_file)
        assert len(mm.list_saved_sessions()) == 2
        assert mm.restore_session(s2) is True
        assert any("SQLite" in t["content"] for t in mm.get_conversation_context())
        assert mm.delete_session(s1) is True
        assert len(mm.list_saved_sessions()) == 1
