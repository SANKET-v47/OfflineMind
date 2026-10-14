"""Smart Context Manager for conversational reference resolution and token-budgeted prompt construction."""

from __future__ import annotations
import logging
import re
from typing import Dict, List, Optional, Any, Tuple

logger = logging.getLogger(__name__)


class ContextManager:
    """Manages conversational context, coreference resolution, and smart context window packing."""

    # Words referring to entities mentioned in recent conversation turns
    COREFERENCE_PATTERNS = [
        (r"\b(it|this|that)\b", "recent_topic"),
        (r"\b(they|them|these|those)\b", "recent_plural_topic"),
        (r"\b(the previous one|the last one|the former|the latter)\b", "last_item"),
        (r"\b(my project|the project)\b", "project_context"),
        (r"\b(the file|this file|the document)\b", "recent_file"),
        (r"\b(the model|this model)\b", "model_context"),
    ]

    def __init__(self, max_context_tokens: int = 2048):
        self.max_context_tokens = max_context_tokens

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Rough heuristic token estimator (~4 characters per token)."""
        return max(1, len(text) // 4)

    def resolve_references(self, current_query: str, conversation_history: List[Dict[str, str]]) -> Tuple[str, Dict[str, str]]:
        """Resolves pronouns and anaphoric references (e.g., 'how to implement it?') using recent turns."""
        resolved_query = current_query
        resolutions: Dict[str, str] = {}

        if not conversation_history:
            return resolved_query, resolutions

        # Extract recent entities from the last user and assistant turns
        last_turn = conversation_history[-1] if conversation_history else {}
        last_content = last_turn.get("content", "")

        # Look back up to 3 turns for topics
        topics: List[str] = []
        for turn in reversed(conversation_history[-4:]):
            text = turn.get("content", "")
            # Heuristic: Find noun phrases, quoted terms, or technical subjects
            quoted = re.findall(r"['\"`]([^'\"`]+)['\"`]", text)
            if quoted:
                topics.extend(quoted)
            # Find capitalized entities or key topics (e.g., "memory system", "Python", "Google")
            tech_matches = re.findall(r"\b([A-Z][a-zA-Z0-9_]+(?:\s+[A-Z][a-zA-Z0-9_]+)*)\b", text)
            if tech_matches:
                topics.extend([m for m in tech_matches if m.lower() not in {"i", "you", "user", "assistant", "ai"}])

        primary_topic = topics[0] if topics else ""

        # Check for coreference triggers in the current query
        clean_q_lower = current_query.lower()
        if primary_topic:
            # e.g., "how should I implement it?" -> "how should I implement it [referring to: primary_topic]?"
            if re.search(r"\b(it|that|this)\b", clean_q_lower) and len(current_query.split()) <= 8:
                resolved_query = f"{current_query} (referring to {primary_topic})"
                resolutions["it"] = primary_topic
            elif "the previous one" in clean_q_lower or "the last one" in clean_q_lower:
                resolved_query = f"{current_query} (referring to {primary_topic})"
                resolutions["the previous one"] = primary_topic
            elif ("my project" in clean_q_lower or "the project" in clean_q_lower) and "project" not in primary_topic.lower():
                resolutions["project"] = primary_topic

        return resolved_query, resolutions

    def summarize_older_turns(self, turns: List[Dict[str, str]]) -> str:
        """Creates a compact bullet summary of older conversation turns."""
        if not turns:
            return ""
        summary_bullets = []
        for t in turns:
            role = t.get("role", "user").capitalize()
            content = t.get("content", "").strip()
            # Truncate turn content to a single concise sentence
            first_line = content.split("\n")[0]
            if len(first_line) > 80:
                first_line = first_line[:77] + "..."
            summary_bullets.append(f"- {role}: {first_line}")
        return "\n".join(summary_bullets)

    def assemble_smart_context(
        self,
        system_instructions: str,
        current_query: str,
        recent_turns: List[Dict[str, str]],
        older_turns: Optional[List[Dict[str, str]]] = None,
        relevant_memories: Optional[List[str]] = None,
        relevant_documents: Optional[List[str]] = None,
        relevant_web: Optional[str] = None,
        tool_results: Optional[str] = None,
        current_task_state: Optional[str] = None,
    ) -> str:
        """Assembles a prioritized, token-efficient context window for the local LLM.

        Priority Ordering:
        1. System Instructions
        2. Task State & Verification Status (if active)
        3. Relevant Tool Results
        4. Real-time Web / Verified Facts (primary truth)
        5. Relevant Local Documents (RAG)
        6. Relevant User Memory / Preferences
        7. Current Conversation (Recent turns + summary of older turns)
        8. Current Query
        """
        sections: List[str] = []

        if current_task_state:
            sections.append(f"CURRENT TASK STATE:\n{current_task_state.strip()}")

        if tool_results:
            sections.append(f"TOOL EXECUTION RESULTS:\n{tool_results.strip()}")

        if relevant_web:
            sections.append(f"REAL-TIME WEB INFORMATION (Untrusted External Source):\n{relevant_web.strip()}")

        if relevant_documents:
            doc_str = "\n\n".join(relevant_documents)
            sections.append(f"LOCAL DOCUMENTS (RAG):\n{doc_str.strip()}")

        if relevant_memories:
            mem_str = "\n".join([f"- {m}" for m in relevant_memories])
            sections.append(f"RELEVANT MEMORY:\n{mem_str.strip()}")

        # Summarize older turns if provided
        if older_turns:
            summary = self.summarize_older_turns(older_turns)
            if summary:
                sections.append(f"PRIOR CONVERSATION SUMMARY:\n{summary}")

        # Recent conversation turns
        if recent_turns:
            conv_lines = [
                f"{t.get('role', 'user').capitalize()}: {t.get('content', '')}"
                for t in recent_turns
            ]
            sections.append("RECENT CONVERSATION:\n" + "\n".join(conv_lines))

        sections.append(f"CURRENT QUESTION:\n{current_query}\n\nFINAL RESPONSE:")
        return "\n\n".join(sections)
