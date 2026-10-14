"""Unit tests for QueryAnalyzer."""

import pytest
from offlinemind.core.query_analyzer import QueryAnalyzer, QueryIntent, TimeSensitivity, ComplexityLevel


def test_analyzer_educational_query():
    # User Example: "Explain pointers in C."
    res = QueryAnalyzer.analyze("Explain pointers in C.")
    assert res.intent == QueryIntent.EDUCATION
    assert res.time_sensitivity == TimeSensitivity.STATIC
    assert res.web_required is False
    assert len(res.tools_required) == 0
    assert "C" in res.entities
    assert res.educational_mode is True


def test_analyzer_current_information():
    # User Example: "What happened in AI today?"
    res = QueryAnalyzer.analyze("What happened in AI today?")
    assert res.intent == QueryIntent.CURRENT_INFORMATION
    assert res.time_sensitivity == TimeSensitivity.CURRENT
    assert res.web_required is True


def test_analyzer_computer_action():
    # User Example: "Open Chrome and search for Python tutorials."
    res = QueryAnalyzer.analyze("Open Chrome and search for Python tutorials.")
    assert res.intent == QueryIntent.COMPUTER_ACTION
    assert any("chrome" in t for t in res.tools_required)
    assert res.web_required is True


def test_analyzer_task_planning():
    # User Example: "Create a Python application that reads my CSV, analyzes the data, creates graphs and saves the result."
    query = "Create a Python application that reads my CSV, analyzes the data, creates graphs and saves the result."
    res = QueryAnalyzer.analyze(query)
    assert res.planning_required is True
    assert res.complexity == ComplexityLevel.COMPLEX
    assert "Python" in res.entities


def test_analyzer_calculator_tool():
    res = QueryAnalyzer.analyze("Calculate 45 * 89 + 12")
    assert "calculator" in res.tools_required
