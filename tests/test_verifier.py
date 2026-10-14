"""Unit tests for ResponseVerifier and SelfCorrectionEngine."""

import pytest
from offlinemind.core.verifier import ResponseVerifier, VerificationStatus, SelfCorrectionEngine


def test_verifier_tool_failure_honesty():
    # If tool failed (e.g., Chrome not found), and response says "Chrome is open", verifier should flag FAILED
    result = ResponseVerifier.verify_response(
        query="Open Chrome",
        response_text="Chrome is open and ready to use.",
        is_online=True,
        web_used=False,
        rag_used=False,
        tool_used=True,
        tool_succeeded=False, # Tool actually failed
    )
    assert result.status == VerificationStatus.FAILED
    assert any("tool reported execution failure" in issue for issue in result.issues)


def test_verifier_clean_response():
    result = ResponseVerifier.verify_response(
        query="What is Python?",
        response_text="Python is a high-level, general-purpose programming language.",
        is_online=True,
        web_used=False,
        rag_used=False,
        tool_used=False,
    )
    assert result.status == VerificationStatus.PASSED
    assert result.confidence_score >= 0.8


def test_self_correction_diagnosis():
    diag = SelfCorrectionEngine.diagnose_and_suggest_fix("FileNotFoundError: [Errno 2] No such file: 'data.csv'", "")
    assert "Missing resource" in diag["diagnosis"]

    diag_syntax = SelfCorrectionEngine.diagnose_and_suggest_fix("SyntaxError: unexpected EOF while parsing", "")
    assert "syntax error" in diag_syntax["diagnosis"]
