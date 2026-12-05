"""Structured 4-Tier Memory System (Short-Term, Long-Term, Episodic, Semantic)."""

from __future__ import annotations
import json
import logging
import uuid
import enum
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

logger = logging.getLogger(__name__)


class MemoryImportance(enum.Enum):
    TEMPORARY = "temporary"   # Math, weather query, ephemeral banter
    USEFUL = "useful"         # Preferences (favorite language, preferred tools)
    IMPORTANT = "important"   # Profile info, name, college, job title
    LONG_TERM = "long_term"   # Critical persistent architectural constraints


class Message:
    """Single turn in a conversation."""

    def __init__(self, role: str, content: str, timestamp: Optional[str] = None):
        self.role = role
        self.content = content
        self.timestamp = timestamp or datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content, "timestamp": self.timestamp}


class MemoryManager:
    """Manages multi-tier local memory with explicit user controls."""

    def __init__(self, memory_dir: Path | str, max_short_term_turns: int = 10):
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.conv_dir = self.memory_dir / "conversations"
        self.conv_dir.mkdir(parents=True, exist_ok=True)
        self.profile_file = self.memory_dir / "user_profile.json"

        self.max_short_term_turns = max_short_term_turns
        self.is_enabled = True
        self.short_term: List[Message] = []
        self._load_long_term()

    def _load_long_term(self) -> None:
        if self.profile_file.exists():
            try:
                with open(self.profile_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self.long_term_facts: Dict[str, Any] = loaded
                else:
                    logger.warning("Unexpected non-dict memory storage in %s; resetting to empty.", self.profile_file)
                    self.long_term_facts = {}
            except Exception as e:
                logger.warning("Failed to load user profile memory: %s", e)
                self.long_term_facts = {}
        else:
            self.long_term_facts = {}

    def _save_long_term(self) -> None:
        with open(self.profile_file, "w", encoding="utf-8") as f:
            json.dump(self.long_term_facts, f, indent=2)

    # 1. Short-Term Memory
    def add_turn(self, role: str, content: str) -> None:
        if not self.is_enabled:
            return
        self.short_term.append(Message(role=role, content=content))
        # Keep within sliding window
        if len(self.short_term) > self.max_short_term_turns * 2:
            self.short_term = self.short_term[-self.max_short_term_turns * 2:]

    def get_conversation_context(self, limit: Optional[int] = None) -> List[Dict[str, str]]:
        if not self.is_enabled:
            return []
        items = self.short_term[-limit:] if limit else self.short_term
        return [m.to_dict() for m in items]

    def clear_short_term(self) -> None:
        self.short_term.clear()

    # 2. Long-Term Memory (User-approved facts)
    def remember_fact(self, key: str, value: Any) -> bool:
        """Saves a long-term fact to disk and returns True only if persistence succeeded."""
        if not self.is_enabled:
            return False
        clean_key = key.strip()
        if not clean_key:
            return False
        self.long_term_facts[clean_key] = value
        try:
            self._save_long_term()
        except Exception as e:
            logger.warning("Failed to save long-term fact '%s': %s", clean_key, e)
            return False
        logger.info("Saved long-term fact: %s = %s", clean_key, value)
        return True

    def forget_fact(self, key: str) -> bool:
        if key in self.long_term_facts:
            del self.long_term_facts[key]
            self._save_long_term()
            return True
        return False

    def get_all_facts(self) -> Dict[str, Any]:
        return dict(self.long_term_facts)

    # Smart Memory Classification & Relevance Retrieval
    @classmethod
    def classify_statement(cls, text: str) -> Tuple[MemoryImportance, Optional[str], Optional[str]]:
        """Classifies information into temporary, useful, important, or long-term.

        Example:
        - "My favorite programming language is Python." -> (USEFUL, 'favorite_programming_language', 'Python')
        - "What is 25 * 5?" -> (TEMPORARY, None, None)
        """
        clean = text.strip()
        lower = clean.lower()

        # Never auto-ingest questions as user facts/preferences
        if clean.endswith("?") or re.match(
            r"^(?:what|why|how|when|where|who|which|do|does|did|can|could|should|would|is|are|will)\b",
            lower,
        ):
            return MemoryImportance.TEMPORARY, None, None

        # Ephemeral / temporary queries
        if re.search(r"\b(calculate|what is \d+|time is it|weather today|hello|hi|hey|bye)\b", lower):
            return MemoryImportance.TEMPORARY, None, None

        # User Profile / Identity
        match_name = re.search(r"\bmy name is ([A-Za-z\s]+)\b", clean, re.IGNORECASE)
        if match_name:
            return MemoryImportance.IMPORTANT, "user_name", match_name.group(1).strip()

        match_college = re.search(r"\bmy college (?:name )?is ([A-Za-z0-9\s]+)\b", clean, re.IGNORECASE)
        if match_college:
            return MemoryImportance.IMPORTANT, "college_name", match_college.group(1).strip()

        # Preferences (Useful)
        match_pref = re.search(r"\bmy favorite ([a-zA-Z\s]+) is ([a-zA-Z0-9_\-\+\#\s]+)\b", clean, re.IGNORECASE)
        if match_pref:
            cat = match_pref.group(1).strip().replace(" ", "_").lower()
            val = match_pref.group(2).strip()
            return MemoryImportance.USEFUL, f"favorite_{cat}", val

        match_like = re.search(r"\bi (?:prefer|like|use) ([a-zA-Z0-9_\-\+\#\s]+)\b", clean, re.IGNORECASE)
        if match_like and len(match_like.group(1).split()) <= 4:
            return MemoryImportance.USEFUL, f"preference_{match_like.group(1).strip().lower()}", clean

        # Long-Term System Constraints
        if re.search(r"\b(always|never|must)\s+(use|format|avoid|include)\b", lower):
            key = f"constraint_{len(clean) % 100}"
            return MemoryImportance.LONG_TERM, key, clean

        return MemoryImportance.TEMPORARY, None, None

    def auto_ingest_if_worthy(self, text: str) -> Optional[Tuple[MemoryImportance, str, Any]]:
        """Automatically saves statement if it qualifies as useful, important, or long-term."""
        importance, key, val = self.classify_statement(text)
        if importance in {MemoryImportance.USEFUL, MemoryImportance.IMPORTANT, MemoryImportance.LONG_TERM} and key and val:
            self.remember_fact(key, val)
            return importance, key, val
        return None

    _RETRIEVAL_STOP_WORDS = frozenset({
        "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could",
        "did", "do", "does", "for", "from", "had", "has", "have", "how", "i",
        "in", "is", "it", "its", "me", "my", "of", "on", "or", "that", "the",
        "this", "to", "was", "we", "were", "what", "when", "where", "which",
        "who", "why", "will", "with", "you", "your",
    })

    def get_relevant_memories(self, query: str, limit: int = 3) -> List[str]:
        """Returns only memories relevant to the query based on meaningful token matching."""
        if not self.is_enabled or not self.long_term_facts:
            return []

        raw_tokens = set(re.findall(r"\w+", query.lower()))
        query_tokens = {t for t in raw_tokens if t not in self._RETRIEVAL_STOP_WORDS and len(t) > 1}
        if not query_tokens:
            return []

        scored_memories: List[Tuple[float, str]] = []

        for key, val in self.long_term_facts.items():
            val_str = str(val)
            mem_text = f"{key.replace('_', ' ')}: {val_str}"
            mem_tokens = {
                t for t in re.findall(r"\w+", mem_text.lower())
                if t not in self._RETRIEVAL_STOP_WORDS and len(t) > 1
            }

            overlap = query_tokens & mem_tokens
            if overlap:
                score = len(overlap) / max(1, len(query_tokens))
                scored_memories.append((score, mem_text))

        # Sort by relevance descending
        scored_memories.sort(key=lambda x: x[0], reverse=True)
        return [mem for _, mem in scored_memories[:limit]]

    # 3. Episodic Memory (Saved sessions)
    def save_session(self, title: str) -> str:
        session_id = f"session_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        data = {
            "session_id": session_id,
            "title": title,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "messages": [m.to_dict() for m in self.short_term],
        }
        file_path = self.conv_dir / f"{session_id}.json"
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return session_id

    def list_saved_sessions(self) -> List[Dict[str, Any]]:
        sessions = []
        for p in self.conv_dir.glob("*.json"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    sessions.append({
                        "session_id": data.get("session_id", p.stem),
                        "title": data.get("title", "Untitled Session"),
                        "saved_at": data.get("saved_at", ""),
                        "turn_count": len(data.get("messages", [])),
                    })
            except Exception:
                pass
        sessions.sort(key=lambda s: s["saved_at"], reverse=True)
        return sessions

    # 4. User Controls: Export, Import, Wipe
    def export_memory(self, export_path: Path | str) -> None:
        dump = {
            "long_term_facts": self.long_term_facts,
            "sessions": [s for s in self.list_saved_sessions()],
            "exported_at": datetime.now(timezone.utc).isoformat(),
        }
        with open(export_path, "w", encoding="utf-8") as f:
            json.dump(dump, f, indent=2)

    def import_memory(self, import_path: Path | str) -> None:
        with open(import_path, "r", encoding="utf-8") as f:
            dump = json.load(f)
        if isinstance(dump, dict) and isinstance(dump.get("long_term_facts"), dict):
            self.long_term_facts.update(dump["long_term_facts"])
            self._save_long_term()

    def clear_all_memory(self) -> None:
        """Deletes all user memory completely."""
        self.short_term.clear()
        self.long_term_facts.clear()
        if self.profile_file.exists():
            self.profile_file.unlink()
        for p in self.conv_dir.glob("*.json"):
            p.unlink()
