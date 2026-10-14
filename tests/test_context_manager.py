"""Unit tests for ContextManager."""

import pytest
from offlinemind.core.context_manager import ContextManager


def test_context_manager_coreference_resolution():
    cm = ContextManager()
    history = [
        {"role": "user", "content": "I am building a local AI memory system."},
        {"role": "assistant", "content": "Memory systems require fast key-value storage and vector search."},
    ]

    resolved, resolutions = cm.resolve_references("How should I implement it?", history)
    assert "referring to" in resolved
    assert "it" in resolutions


def test_context_manager_previous_one_resolution():
    cm = ContextManager()
    history = [
        {"role": "user", "content": "Tell me about DuckDuckGo and Google."},
        {"role": "assistant", "content": "Google has real-time results while DuckDuckGo emphasizes privacy."},
    ]

    resolved, resolutions = cm.resolve_references("Explain the previous one", history)
    assert "referring to" in resolved
    assert "the previous one" in resolutions


def test_context_manager_older_turns_summary():
    cm = ContextManager()
    older = [
        {"role": "user", "content": "What is Python?\nPython is an interpreted language."},
        {"role": "assistant", "content": "Python is widely used in AI, scripting, and backend web development."},
    ]
    summary = cm.summarize_older_turns(older)
    assert "- User: What is Python?" in summary
    assert "- Assistant: Python is widely used in AI" in summary


def test_context_manager_assemble_smart_context():
    cm = ContextManager()
    ctx = cm.assemble_smart_context(
        system_instructions="You are OfflineMind.",
        current_query="How do I use memory?",
        recent_turns=[{"role": "user", "content": "I like Python"}],
        relevant_memories=["User prefers Python 3.12"],
        relevant_documents=["Doc 1: Memory architecture"],
        relevant_web="DuckDuckGo result",
        tool_results="Calculator: 2+2=4",
        current_task_state="Step 1 completed",
    )
    assert "CURRENT TASK STATE:" in ctx
    assert "TOOL EXECUTION RESULTS:" in ctx
    assert "REAL-TIME WEB INFORMATION" in ctx
    assert "LOCAL DOCUMENTS (RAG):" in ctx
    assert "RELEVANT MEMORY:" in ctx
    assert "CURRENT QUESTION:\nHow do I use memory?" in ctx
