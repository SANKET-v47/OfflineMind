"""Smart Intent Query Router distinguishing local reasoning, web search, documents, and tools."""

from __future__ import annotations
import enum
import re
from typing import Dict, List, Optional, Set, Tuple


class RouteIntent(enum.Enum):
    LOCAL_ONLY = "LOCAL_ONLY"
    WEB_REQUIRED = "WEB_REQUIRED"
    WEB_OPTIONAL = "WEB_OPTIONAL"
    LOCAL_DOCUMENT_REQUIRED = "LOCAL_DOCUMENT_REQUIRED"
    TOOL_REQUIRED = "TOOL_REQUIRED"


class RouteTarget(enum.Enum):
    LOCAL_LLM = "LOCAL_LLM"
    MEMORY = "MEMORY"
    RAG = "RAG"
    WEB = "WEB"
    TOOL = "TOOL"
    PLANNER = "PLANNER"
    MULTI_STEP_AGENT = "MULTI_STEP_AGENT"


from offlinemind.web.normalizer import QueryNormalizer


class QueryRouter:
    """Classifies user queries into optimal routing strategies."""

    # Keywords strictly requiring live internet intelligence
    WEB_KEYWORDS: Set[str] = {
        "today", "current", "currently", "latest", "recent", "recently", "news",
        "weather", "forecast", "stock", "stocks", "ticker", "price of",
        "announcement", "released", "release notes", "who won", "breaking",
        "right now", "update on", "live", "trending", "score", "scores",
        "deepseek", "grok", "gemini", "claude", "copilot", "qwen", "mistral",
        "iphone", "android", "version", "release", "releases", "update", "updates",
        "2024", "2025", "2026", "2027", "election", "elections", "specs", "review",
    }

    # Document-related cues
    DOCUMENT_KEYWORDS: Set[str] = {
        "pdf", "docx", "document", "this file", "my notes", "summarize file",
        "attached", "uploaded", "read file", "parse file",
    }

    # Tool-related cues
    TOOL_KEYWORDS: Set[str] = {
        "calculate", "run command", "create file", "delete file", "save to file",
        "open browser", "system info", "disk space", "math evaluate",
        "battery", "cpu", "ram", "running processes", "list processes",
        "open settings", "remind me", "clipboard", "organize downloads", "organize desktop",
        "on android", "on my phone", "my phone", "notify phone",
    }

    # Semantic entity & leadership patterns requiring live or verified lookup
    SEMANTIC_WEB_PATTERNS: List[str] = [
        r"\bwho (is|was|are|leads|runs|founded|heads)\b",
        r"\b(ceo|cto|cfo|president|prime minister|founder|chairman|owner|leader|head) of\b",
        r"\b(capital|population|net worth|gdp|price|stock price|founder|weather|score) of\b",
        r"\bwho won\b",
        r"\bwhen (is|was|will be|did)\b",
        r"\b(what is the|what's the) (price|cost|weather|forecast|score|capital)\b",
        r"\b(tell me about|what is|what are|info on|overview of)\s+(deepseek|grok|gemini|claude|chatgpt|copilot|qwen|iphone|samsung|pixel|react \d+|python 3\.\d+)\b",
        r"\b(202[4-9]|203[0-9])\b",
    ]

    @classmethod
    def route(cls, query: str, has_attached_docs: bool = False) -> Tuple[RouteIntent, str]:
        """Analyzes query and returns optimal RouteIntent and human-readable reasoning."""
        # Auto-correct typos first
        normalized_q, _ = QueryNormalizer.normalize(query)
        clean_q = normalized_q.strip().lower()
        words = set(re.findall(r"\w+", clean_q))

        # 1. Document ingestion / retrieval priority
        if has_attached_docs or any(kw in clean_q for kw in cls.DOCUMENT_KEYWORDS):
            return RouteIntent.LOCAL_DOCUMENT_REQUIRED, "Query targets local document or uploaded file."

        # 2. Tool execution priority
        if any(kw in clean_q for kw in cls.TOOL_KEYWORDS):
            return RouteIntent.TOOL_REQUIRED, "Query requires execution of a local tool or calculation."

        # 3. Semantic entity, role, or factual question patterns
        for pat in cls.SEMANTIC_WEB_PATTERNS:
            if re.search(pat, clean_q):
                return RouteIntent.WEB_REQUIRED, f"Query requests real-world entity/role/factual information (matched: {pat})."

        # 4. Time-sensitive / Current web information check (exact + fuzzy)
        matched_web_terms = words & cls.WEB_KEYWORDS or [kw for kw in cls.WEB_KEYWORDS if kw in clean_q]
        if matched_web_terms:
            return RouteIntent.WEB_REQUIRED, f"Query references time-sensitive content ({', '.join(matched_web_terms)})."

        # 5. Default: Local high-speed LLM generation & local fact store
        return RouteIntent.LOCAL_ONLY, "General query answered effectively by local neural weights and facts."

    @classmethod
    def route_multi(cls, query: str, has_attached_docs: bool = False) -> Set[RouteTarget]:
        """Returns all required targets across multiple routes (e.g. Memory + RAG + Web + LLM)."""
        normalized_q, _ = QueryNormalizer.normalize(query)
        clean_q = normalized_q.strip().lower()
        targets: Set[RouteTarget] = {RouteTarget.LOCAL_LLM}

        # 1. Check Memory cues
        if any(term in clean_q for term in ["remember", "my project", "my preference", "preference", "what did i say", "my car", "my college"]):
            targets.add(RouteTarget.MEMORY)

        # 2. Check Document / RAG cues
        if (
            has_attached_docs
            or any(kw in clean_q for kw in cls.DOCUMENT_KEYWORDS)
            or "project" in clean_q
            or "documentation" in clean_q
            or "codebase" in clean_q
        ):
            targets.add(RouteTarget.RAG)

        # 3. Check Web cues
        words = set(re.findall(r"\w+", clean_q))
        has_web_terms = bool(words & cls.WEB_KEYWORDS or [kw for kw in cls.WEB_KEYWORDS if kw in clean_q])
        has_semantic_web = any(re.search(pat, clean_q) for pat in cls.SEMANTIC_WEB_PATTERNS)
        if has_web_terms or has_semantic_web or "latest" in clean_q or "compare with" in clean_q:
            targets.add(RouteTarget.WEB)

        # 4. Check Tool cues
        if any(kw in clean_q for kw in cls.TOOL_KEYWORDS) or re.search(r"\b(open|launch|calculate)\b", clean_q):
            targets.add(RouteTarget.TOOL)

        # 5. Check Planner / Multi-step Agent cues
        if re.search(r"\b(create.*application|develop.*system|step by step plan|pipeline|build.*and test)\b", clean_q):
            targets.add(RouteTarget.PLANNER)
            targets.add(RouteTarget.MULTI_STEP_AGENT)

        return targets
