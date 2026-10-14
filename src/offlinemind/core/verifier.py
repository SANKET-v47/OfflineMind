"""Response Verifier and Self-Correction Layer: validates grounding, checks contradictions, and handles error recovery."""

from __future__ import annotations
from dataclasses import dataclass, field
import enum
import logging
import re
from typing import Dict, List, Optional, Any, Tuple

logger = logging.getLogger(__name__)


class VerificationStatus(enum.Enum):
    PASSED = "passed"
    WARNING = "warning"
    FAILED = "failed"


@dataclass
class VerificationResult:
    status: VerificationStatus
    checks: Dict[str, bool] = field(default_factory=dict)
    confidence_score: float = 1.0
    issues: List[str] = field(default_factory=list)
    remediation_suggestion: Optional[str] = None

    def is_reliable(self) -> bool:
        return self.status != VerificationStatus.FAILED


class ResponseVerifier:
    """Validates model responses, tool outputs, and factual grounding before returning to the user."""

    # Hallucination cues for offline state
    OFFLINE_HALLUCINATION_TRIGGERS = [
        r"\btoday in \w+ (breaking|news)\b",
        r"\bthe current price right now is\b",
    ]

    # Contradiction indicators (stating something is X and then not X)
    CONTRADICTION_PATTERNS = [
        (r"\bis (enabled|active|running)\b", r"\bis (disabled|inactive|stopped)\b"),
        (r"\bsucceeded\b", r"\bfailed\b"),
    ]

    @classmethod
    def verify_response(
        cls,
        query: str,
        response_text: str,
        is_online: bool,
        web_used: bool,
        rag_used: bool,
        tool_used: bool,
        tool_succeeded: Optional[bool] = None,
    ) -> VerificationResult:
        """Runs multi-point validation across response text."""
        issues: List[str] = []
        checks: Dict[str, bool] = {}
        confidence = 1.0

        # Check 1: Tool execution verification
        # The AI must NOT claim a tool succeeded if the tool actually failed
        if tool_used and tool_succeeded is False:
            if re.search(r"\b(is open|successfully|opened|completed)\b", response_text, re.IGNORECASE):
                issues.append("Response claims tool succeeded, but tool reported execution failure.")
                checks["tool_grounding"] = False
                confidence -= 0.5
            else:
                checks["tool_grounding"] = True
        else:
            checks["tool_grounding"] = True

        # Check 2: Offline hallucination check
        # When offline, the AI must NOT claim to have verified today's live information
        if not is_online and not web_used:
            for pat in cls.OFFLINE_HALLUCINATION_TRIGGERS:
                if re.search(pat, response_text, re.IGNORECASE):
                    issues.append("Response makes live time-sensitive claims while system is offline.")
                    checks["offline_honesty"] = False
                    confidence -= 0.4
                    break
            else:
                checks["offline_honesty"] = True
        else:
            checks["offline_honesty"] = True

        # Check 3: Unsupported certainty when empty context
        if not response_text.strip():
            issues.append("Generated response is empty.")
            checks["non_empty"] = False
            confidence = 0.0
        else:
            checks["non_empty"] = True

        # Check 4: Contradiction check
        has_contradiction = False
        lower_resp = response_text.lower()
        for p1, p2 in cls.CONTRADICTION_PATTERNS:
            if re.search(p1, lower_resp) and re.search(p2, lower_resp):
                # Only flag if within small proximity
                has_contradiction = True
                break
        checks["no_direct_contradictions"] = not has_contradiction
        if has_contradiction:
            confidence -= 0.2
            issues.append("Detected possible self-contradiction in response.")

        # Determine final status
        # Critical checks must strictly pass
        if checks.get("tool_grounding") is False or checks.get("offline_honesty") is False or checks.get("non_empty") is False:
            status = VerificationStatus.FAILED
            remediation = "Regenerate answer or explain limitation honestly without making false claims."
        elif confidence >= 0.8:
            status = VerificationStatus.PASSED
            remediation = None
        else:
            status = VerificationStatus.WARNING
            remediation = "Add disclaimer or verify with user."

        return VerificationResult(
            status=status,
            checks=checks,
            confidence_score=max(0.0, round(confidence, 2)),
            issues=issues,
            remediation_suggestion=remediation,
        )


class SelfCorrectionEngine:
    """Manages iterative code/execution debugging and retry loops."""

    MAX_RETRIES: int = 3

    @classmethod
    def diagnose_and_suggest_fix(cls, error_text: str, context: str) -> Dict[str, str]:
        """Analyzes an error message and suggests concrete remedy."""
        error_lower = error_text.lower()
        if "not found" in error_lower or "no such file" in error_lower:
            return {
                "diagnosis": "Missing resource or path does not exist",
                "fix": "Verify filepath or look for fallback system binary",
            }
        elif "syntaxerror" in error_lower:
            return {
                "diagnosis": "Python code syntax error",
                "fix": "Check indentation, mismatched quotes, or missing parentheses",
            }
        elif "zerodivisionerror" in error_lower:
            return {
                "diagnosis": "Division by zero",
                "fix": "Ensure divisor is non-zero before calculation",
            }
        elif "timeout" in error_lower:
            return {
                "diagnosis": "Network or process execution timed out",
                "fix": "Increase timeout threshold or use cached local knowledge",
            }
        return {
            "diagnosis": "General runtime exception",
            "fix": "Log traceback and notify user with actionable diagnostic details",
        }
