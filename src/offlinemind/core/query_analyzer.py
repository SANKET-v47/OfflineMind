"""Query Analyzer: deep semantic parsing of intent, entities, time sensitivity, tools, and complexity."""

from __future__ import annotations
from dataclasses import dataclass, field
import enum
import re
from typing import List, Set, Optional, Dict, Any


class QueryIntent(enum.Enum):
    EDUCATION = "education"
    CURRENT_INFORMATION = "current_information"
    COMPUTER_ACTION = "computer_action"
    FILE_OPERATION = "file_operation"
    TASK_PLANNING = "task_planning"
    CODE_GENERATION = "code_generation"
    MEMORY_OPERATION = "memory_operation"
    CONVERSATIONAL = "conversational"


class TimeSensitivity(enum.Enum):
    STATIC = "static"             # Timeless facts, math, algorithms, code syntax
    CURRENT = "current"           # Today, right now, breaking, current price, active leaders
    HISTORICAL = "historical"     # Past dates, years, historical timelines


class ComplexityLevel(enum.Enum):
    SIMPLE = "simple"             # Single-turn Q&A, basic facts, math calculations
    MODERATE = "moderate"         # Explanations with examples, multi-attribute comparisons
    COMPLEX = "complex"           # Multi-step projects, code creation + testing, deep research


@dataclass
class AnalyzedQuery:
    raw_query: str
    normalized_query: str
    intent: QueryIntent
    topic: str
    entities: List[str] = field(default_factory=list)
    time_sensitivity: TimeSensitivity = TimeSensitivity.STATIC
    web_required: bool = False
    tools_required: List[str] = field(default_factory=list)
    memory_required: bool = False
    rag_required: bool = False
    planning_required: bool = False
    complexity: ComplexityLevel = ComplexityLevel.SIMPLE
    educational_mode: bool = False
    reasoning: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent": self.intent.value,
            "topic": self.topic,
            "entities": self.entities,
            "time_sensitivity": self.time_sensitivity.value,
            "web_required": self.web_required,
            "tools_required": self.tools_required,
            "memory_required": self.memory_required,
            "rag_required": self.rag_required,
            "planning_required": self.planning_required,
            "complexity": self.complexity.value,
            "educational_mode": self.educational_mode,
            "reasoning": self.reasoning,
        }


class QueryAnalyzer:
    """Analyzes user requests into structured, actionable understanding."""

    # Time-sensitive terms
    TEMPORAL_PATTERNS = [
        r"\b(today|tonight|right now|currently|current|latest|recent|recently|breaking|live|newest)\b",
        r"\b(this week|this month|this year|202[4-9]|203[0-9])\b",
    ]

    # Education / concept explanation triggers
    EDUCATION_PATTERNS = [
        r"\b(explain|teach me|what is|how does|how do|understanding|concept of|difference between|why is|tutorial)\b",
    ]

    # Computer action / application triggers
    ACTION_PATTERNS = [
        r"\b(open|launch|start|run|close)\s+(chrome|notepad|calculator|browser|terminal|cmd|powershell|app|application)\b",
    ]

    # Multi-step planning triggers
    PLANNING_PATTERNS = [
        r"\b(build|create (?:a |an )?(?:[a-zA-Z0-9_\-\+]+\s+)?(?:application|program|script|app)|develop|step by step plan|pipeline|workflow)\b",
        r"\b(?:create|make|generate|build)\s+(?:a\s+)?(?:[a-zA-Z0-9_\-\+]+\s+)?plan\b",
        r"\b(read.*analyze.*and save|download.*process.*and store)\b",
    ]

    # File operation patterns
    FILE_PATTERNS = [
        r"\b(read file|write file|save file|delete file|inspect csv|read csv|load document|pdf)\b",
    ]

    # Calculator / Math patterns
    MATH_PATTERNS = [
        r"\b(calculate|evaluate|solve|\d+\s*[\+\-\*\/]\s*\d+)\b",
    ]

    @classmethod
    def analyze(cls, query: str, has_attached_docs: bool = False) -> AnalyzedQuery:
        from offlinemind.web.normalizer import QueryNormalizer
        norm_q, _ = QueryNormalizer.normalize(query)
        clean_q = norm_q.strip()
        lower_q = clean_q.lower()

        entities = cls._extract_entities(clean_q)
        topic = cls._extract_topic(clean_q, lower_q)

        # 1. Detect Time Sensitivity
        time_sens = TimeSensitivity.STATIC
        for pat in cls.TEMPORAL_PATTERNS:
            if re.search(pat, lower_q):
                time_sens = TimeSensitivity.CURRENT
                break

        # 2. Detect Intent & Required Components
        tools: List[str] = []
        planning_required = False
        educational_mode = False
        rag_required = has_attached_docs
        memory_required = False
        web_required = False
        intent = QueryIntent.CONVERSATIONAL
        complexity = ComplexityLevel.SIMPLE

        # Check memory triggers
        if lower_q.startswith("remember ") or "do you remember" in lower_q or "my project" in lower_q or "my preference" in lower_q:
            memory_required = True
            intent = QueryIntent.MEMORY_OPERATION

        # Check computer actions
        for pat in cls.ACTION_PATTERNS:
            match = re.search(pat, lower_q)
            if match:
                intent = QueryIntent.COMPUTER_ACTION
                target_app = match.group(2)
                tools.append(f"app_{target_app}")
                if "search" in lower_q or "browser" in target_app or "chrome" in target_app:
                    web_required = True

        # Check math
        for pat in cls.MATH_PATTERNS:
            if re.search(pat, lower_q):
                tools.append("calculator")
                if intent == QueryIntent.CONVERSATIONAL:
                    intent = QueryIntent.COMPUTER_ACTION

        # Check file operations
        for pat in cls.FILE_PATTERNS:
            if re.search(pat, lower_q):
                intent = QueryIntent.FILE_OPERATION
                tools.append("file_tool")
                rag_required = True

        # Check planning
        for pat in cls.PLANNING_PATTERNS:
            if re.search(pat, lower_q):
                planning_required = True
                complexity = ComplexityLevel.COMPLEX
                if intent in {QueryIntent.CONVERSATIONAL, QueryIntent.COMPUTER_ACTION}:
                    intent = QueryIntent.TASK_PLANNING

        # Check educational explanation
        if intent == QueryIntent.CONVERSATIONAL:
            for pat in cls.EDUCATION_PATTERNS:
                if re.search(pat, lower_q):
                    intent = QueryIntent.EDUCATION
                    educational_mode = True
                    complexity = ComplexityLevel.MODERATE
                    break

        # Check current information / web requirements
        if time_sens == TimeSensitivity.CURRENT:
            web_required = True
            if intent == QueryIntent.CONVERSATIONAL:
                intent = QueryIntent.CURRENT_INFORMATION

        # Check entity leadership or real-world lookup
        from offlinemind.web.router import QueryRouter
        for pat in QueryRouter.SEMANTIC_WEB_PATTERNS:
            if re.search(pat, lower_q):
                web_required = True
                if intent == QueryIntent.CONVERSATIONAL:
                    intent = QueryIntent.CURRENT_INFORMATION
                break

        # Check document keywords
        if any(kw in lower_q for kw in ["document", "pdf", "file", "notes", "handbook", "desk"]):
            rag_required = True

        # Formulate reasoning summary
        reasoning = (
            f"Detected intent '{intent.value}' on topic '{topic}'. "
            f"Time: {time_sens.value}, Web: {web_required}, Tools: {tools or 'None'}, "
            f"Planning: {planning_required}, Complexity: {complexity.value}."
        )

        return AnalyzedQuery(
            raw_query=query,
            normalized_query=clean_q,
            intent=intent,
            topic=topic,
            entities=entities,
            time_sensitivity=time_sens,
            web_required=web_required,
            tools_required=tools,
            memory_required=memory_required,
            rag_required=rag_required,
            planning_required=planning_required,
            complexity=complexity,
            educational_mode=educational_mode,
            reasoning=reasoning,
        )

    @classmethod
    def _extract_entities(cls, text: str) -> List[str]:
        """Extracts named entities or key subjects from query text."""
        # Common known tech companies, languages, operating systems
        known_entities = [
            "Google", "Microsoft", "Apple", "Amazon", "Tesla", "OpenAI", "Meta", "Nvidia",
            "Python", "C", "C++", "Java", "Rust", "Linux", "Windows", "Chrome", "Notepad",
            "Sundar Pichai", "Satya Nadella", "Sam Altman", "Elon Musk",
        ]
        found = []
        for entity in known_entities:
            if re.search(rf"\b{re.escape(entity)}\b", text, re.IGNORECASE):
                found.append(entity)
        return found

    @classmethod
    def _extract_topic(cls, text: str, lower_text: str) -> str:
        """Determines the core topic of the query."""
        # Remove common prefixes
        cleaned = re.sub(
            r"^(explain|tell me about|what is|how to|who is|calculate|solve|remember that)\s+",
            "",
            lower_text,
            flags=re.IGNORECASE,
        ).strip(" ?.")
        return cleaned if cleaned else text
