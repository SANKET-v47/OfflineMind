"""Structured 4-Tier Memory System (Short-Term, Long-Term, Episodic, Semantic)."""

from __future__ import annotations
import enum
import hashlib
import json
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

logger = logging.getLogger(__name__)

_MEMORY_STOPWORDS = {
    "what", "is", "are", "was", "were", "my", "me", "i", "the", "a", "an",
    "of", "and", "or", "in", "on", "at", "to", "for", "do", "does", "did",
    "you", "your", "about", "tell", "give", "can", "please", "how", "who",
}

_MEMORY_SYNONYMS: Dict[str, set[str]] = {
    "university": {"college", "institute", "school", "campus"},
    "college": {"university", "institute", "school", "campus"},
    "coding": {"programming", "developer", "software", "code"},
    "programming": {"coding", "code", "language", "developer"},
    "job": {"work", "role", "title", "career", "profession"},
    "city": {"location", "town", "place", "live"},
}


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
    """Manages multi-tier local memory with explicit user controls and atomic persistence."""

    def __init__(self, memory_dir: Path | str, max_short_term_turns: int = 10):
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.conv_dir = self.memory_dir / "conversations"
        self.conv_dir.mkdir(parents=True, exist_ok=True)
        self.profile_file = self.memory_dir / "user_profile.json"

        self.max_short_term_turns = max_short_term_turns
        self.is_enabled = True
        self.short_term: List[Message] = []
        self.long_term_facts: Dict[str, Any] = {}
        self._load_long_term()

    def _atomic_write_json(self, target_path: Path, payload: Any) -> None:
        """Serializes payload first, then writes atomically via temp file + os.replace."""
        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(target_path.parent), suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(serialized)
            os.replace(tmp_path, target_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def _load_long_term(self) -> None:
        if self.profile_file.exists():
            try:
                with open(self.profile_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.long_term_facts = data
                else:
                    logger.warning(
                        "Invalid user profile format (expected dict, got %s); resetting.",
                        type(data).__name__,
                    )
                    self.long_term_facts = {}
            except Exception as e:
                logger.warning("Failed to load user profile memory: %s", e)
                self.long_term_facts = {}
        else:
            self.long_term_facts = {}

    def _save_long_term(self, facts: Optional[Dict[str, Any]] = None) -> None:
        data = self.long_term_facts if facts is None else facts
        self._atomic_write_json(self.profile_file, data)

    # 1. Short-Term Memory
    def add_turn(self, role: str, content: str) -> None:
        if not self.is_enabled:
            return
        clean_role = (role or "").strip()
        clean_content = (content or "").strip()
        if not clean_role or not clean_content:
            return
        self.short_term.append(Message(role=clean_role, content=clean_content))
        # Keep within sliding window
        if len(self.short_term) > self.max_short_term_turns * 2:
            self.short_term = self.short_term[-self.max_short_term_turns * 2:]

    def get_conversation_context(self, limit: Optional[int] = None) -> List[Dict[str, str]]:
        if not self.is_enabled:
            return []
        if limit is not None and limit <= 0:
            return []
        items = self.short_term[-limit:] if limit else self.short_term
        return [m.to_dict() for m in items]

    def clear_short_term(self) -> None:
        self.short_term.clear()

    # 2. Long-Term Memory (User-approved facts)
    def remember_fact(self, key: str, value: Any) -> None:
        if not self.is_enabled:
            return
        clean_key = (key or "").strip()
        if not clean_key:
            raise ValueError("Memory key cannot be empty.")
        if value is None or (isinstance(value, str) and not value.strip()):
            raise ValueError("Memory value cannot be empty.")

        clean_val = value.strip() if isinstance(value, str) else value
        candidate = dict(self.long_term_facts)
        candidate[clean_key] = clean_val
        # Serialize & persist first so RAM is never polluted on TypeError/IOError
        self._save_long_term(candidate)
        self.long_term_facts = candidate
        logger.info("Saved long-term fact: %s", clean_key)

    def update_fact(self, key: str, value: Any) -> bool:
        """Updates an existing long-term memory key. Returns False if key does not exist."""
        clean_key = (key or "").strip()
        if not clean_key or clean_key not in self.long_term_facts:
            return False
        self.remember_fact(clean_key, value)
        return True

    def forget_fact(self, key: str) -> bool:
        clean_key = (key or "").strip()
        if clean_key and clean_key in self.long_term_facts:
            candidate = dict(self.long_term_facts)
            del candidate[clean_key]
            self._save_long_term(candidate)
            self.long_term_facts = candidate
            return True
        return False

    def get_all_facts(self) -> Dict[str, Any]:
        if not self.is_enabled:
            return {}
        return dict(self.long_term_facts)

    # Smart Memory Classification & Relevance Retrieval
    @classmethod
    def classify_statement(cls, text: str) -> Tuple[MemoryImportance, Optional[str], Optional[str]]:
        """Classifies information into temporary, useful, important, or long-term."""
        clean = (text or "").strip()
        if not clean:
            return MemoryImportance.TEMPORARY, None, None

        lower = clean.lower()

        # Ephemeral math / clock / weather queries
        if re.search(r"\b(calculate|what is \d+|time is it|weather today)\b", lower):
            return MemoryImportance.TEMPORARY, None, None

        # Strip polite leading greeting before checking identity/preferences (e.g., "Hello, my name is Sanket")
        body = re.sub(r"^(?:hello|hi|hey)\b[,!.\s]*", "", clean, flags=re.IGNORECASE).strip()
        if not body or re.fullmatch(r"(?:hello|hi|hey|bye|goodbye)[!.]*", lower):
            return MemoryImportance.TEMPORARY, None, None

        # User Profile / Identity (stop at clause boundaries)
        match_name = re.search(
            r"\bmy name is ([A-Za-z][A-Za-z\s.'-]{0,48}?)(?=\s*(?:[,.;!?]|\band\b|\bbut\b|$))",
            body,
            re.IGNORECASE,
        )
        if match_name:
            return MemoryImportance.IMPORTANT, "user_name", match_name.group(1).strip()

        match_college = re.search(
            r"\bmy college (?:name )?is ([A-Za-z0-9][A-Za-z0-9\s.&'-]{0,80}?)(?=\s*(?:[,.;!?]|\band\b|\bbut\b|$))",
            body,
            re.IGNORECASE,
        )
        if match_college:
            return MemoryImportance.IMPORTANT, "college_name", match_college.group(1).strip()

        # Preferences (Useful)
        match_pref = re.search(
            r"\bmy favorite ([a-zA-Z\s]{1,40}?) is ([a-zA-Z0-9_\-\+\#\s]{1,60}?)(?=\s*(?:[,.;!?]|\band\b|\bbut\b|$))",
            body,
            re.IGNORECASE,
        )
        if match_pref:
            cat = re.sub(r"\s+", "_", match_pref.group(1).strip().lower())
            val = match_pref.group(2).strip()
            return MemoryImportance.USEFUL, f"favorite_{cat}", val

        match_like = re.search(
            r"\bi (?:prefer|like|use) ([a-zA-Z0-9_\-\+\#\s]{1,50}?)(?=\s*(?:[,.;!?]|\band\b|\bbut\b|$))",
            body,
            re.IGNORECASE,
        )
        if match_like and 1 <= len(match_like.group(1).split()) <= 4:
            pref_slug = re.sub(r"\s+", "_", match_like.group(1).strip().lower())
            return MemoryImportance.USEFUL, f"preference_{pref_slug}", body

        # Long-Term System Constraints (collision-free deterministic hash key)
        if re.search(r"\b(always|never|must)\s+(use|format|avoid|include)\b", body.lower()):
            digest = hashlib.blake2b(body.lower().encode("utf-8"), digest_size=4).hexdigest()
            return MemoryImportance.LONG_TERM, f"constraint_{digest}", body

        return MemoryImportance.TEMPORARY, None, None

    def auto_ingest_if_worthy(self, text: str) -> Optional[Tuple[MemoryImportance, str, Any]]:
        """Automatically saves statement if it qualifies as useful, important, or long-term."""
        if not self.is_enabled:
            return None
        importance, key, val = self.classify_statement(text)
        if importance in {MemoryImportance.USEFUL, MemoryImportance.IMPORTANT, MemoryImportance.LONG_TERM} and key and val:
            # Skip redundant write if exact same key & value already stored
            if self.long_term_facts.get(key) == val:
                return importance, key, val
            self.remember_fact(key, val)
            return importance, key, val
        return None

    def get_relevant_memories(self, query: str, limit: int = 3) -> List[str]:
        """Returns memories relevant to the query via token, synonym, and substring matching."""
        if not self.is_enabled or not self.long_term_facts or not query or not query.strip():
            return []

        raw_tokens = re.findall(r"[a-z0-9_]+", query.lower())
        query_tokens = {t for t in raw_tokens if t not in _MEMORY_STOPWORDS}
        if not query_tokens:
            query_tokens = set(raw_tokens)
        if not query_tokens:
            return []

        # Expand query tokens with lightweight synonyms
        expanded_tokens = set(query_tokens)
        for t in query_tokens:
            if t in _MEMORY_SYNONYMS:
                expanded_tokens.update(_MEMORY_SYNONYMS[t])

        scored_memories: List[Tuple[float, str]] = []
        for key, val in self.long_term_facts.items():
            val_str = str(val)
            mem_text = f"{key.replace('_', ' ')}: {val_str}"
            mem_lower = mem_text.lower()
            mem_tokens = set(re.findall(r"[a-z0-9_]+", mem_lower))

            # 1. Exact/synonym token overlap
            direct_hits = len(query_tokens & mem_tokens)
            synonym_hits = len((expanded_tokens - query_tokens) & mem_tokens) * 0.8

            # 2. Substring/prefix match for partial technical terms (e.g., "sql" -> "sqlite")
            substring_hits = 0.0
            for qt in query_tokens:
                if qt not in mem_tokens and len(qt) >= 3:
                    if any(qt in mt or (len(mt) >= 4 and mt[:4] == qt[:4]) for mt in mem_tokens):
                        substring_hits += 0.65

            total_score = (direct_hits + synonym_hits + substring_hits) / max(1, len(query_tokens))
            if total_score > 0.0:
                scored_memories.append((total_score, mem_text))

        scored_memories.sort(key=lambda x: x[0], reverse=True)
        return [mem for _, mem in scored_memories[:limit]]

    # 3. Episodic Memory (Saved sessions)
    def _safe_session_path(self, session_id: str) -> Optional[Path]:
        clean_id = (session_id or "").strip()
        if not clean_id or not re.fullmatch(r"[A-Za-z0-9_.-]+", clean_id):
            return None
        candidate = (self.conv_dir / f"{clean_id}.json").resolve()
        if candidate.parent != self.conv_dir.resolve():
            return None
        return candidate

    def save_session(self, title: str) -> str:
        ts = datetime.now(timezone.utc)
        session_id = f"session_{ts.strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:4]}"
        data = {
            "session_id": session_id,
            "title": (title or "Untitled Session").strip(),
            "saved_at": ts.isoformat(),
            "messages": [m.to_dict() for m in self.short_term],
        }
        file_path = self.conv_dir / f"{session_id}.json"
        self._atomic_write_json(file_path, data)
        return session_id

    def load_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Loads a saved episodic session payload by ID."""
        file_path = self._safe_session_path(session_id)
        if not file_path or not file_path.exists():
            return None
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception as e:
            logger.warning("Failed to load session '%s': %s", session_id, e)
            return None

    def restore_session(self, session_id: str) -> bool:
        """Restores a saved episodic session's messages into short-term memory."""
        data = self.load_session(session_id)
        if not data or not isinstance(data.get("messages"), list):
            return False
        self.short_term.clear()
        for msg in data["messages"]:
            if isinstance(msg, dict) and msg.get("role") and msg.get("content"):
                self.short_term.append(
                    Message(
                        role=str(msg["role"]),
                        content=str(msg["content"]),
                        timestamp=msg.get("timestamp"),
                    )
                )
        if len(self.short_term) > self.max_short_term_turns * 2:
            self.short_term = self.short_term[-self.max_short_term_turns * 2:]
        return True

    def delete_session(self, session_id: str) -> bool:
        """Deletes a saved episodic session file."""
        file_path = self._safe_session_path(session_id)
        if file_path and file_path.exists():
            file_path.unlink()
            return True
        return False

    def search_sessions(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Searches saved episodic sessions by title and message content."""
        if not query or not query.strip():
            return []
        q_tokens = set(re.findall(r"[a-z0-9_]+", query.lower())) - _MEMORY_STOPWORDS
        if not q_tokens:
            q_tokens = set(re.findall(r"[a-z0-9_]+", query.lower()))
        matches: List[Tuple[float, Dict[str, Any]]] = []
        for meta in self.list_saved_sessions():
            data = self.load_session(meta["session_id"])
            if not data:
                continue
            full_text = data.get("title", "") + " " + " ".join(
                m.get("content", "") for m in data.get("messages", []) if isinstance(m, dict)
            )
            tokens = set(re.findall(r"[a-z0-9_]+", full_text.lower()))
            overlap = len(q_tokens & tokens)
            if overlap > 0:
                matches.append((overlap / max(1, len(q_tokens)), meta))
        matches.sort(key=lambda x: x[0], reverse=True)
        return [m for _, m in matches[:limit]]

    def list_saved_sessions(self) -> List[Dict[str, Any]]:
        sessions = []
        for p in self.conv_dir.glob("*.json"):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    continue
                messages = data.get("messages", [])
                sessions.append({
                    "session_id": data.get("session_id", p.stem),
                    "title": data.get("title", "Untitled Session"),
                    "saved_at": data.get("saved_at", ""),
                    "turn_count": len(messages) if isinstance(messages, list) else 0,
                })
            except Exception as e:
                logger.debug("Skipping unreadable session file %s: %s", p.name, e)
        sessions.sort(key=lambda s: s["saved_at"], reverse=True)
        return sessions

    # 4. User Controls: Export, Import, Wipe
    def export_memory(self, export_path: Path | str) -> None:
        full_sessions: List[Dict[str, Any]] = []
        for meta in self.list_saved_sessions():
            full_data = self.load_session(meta["session_id"])
            if full_data:
                entry = dict(meta)
                entry["messages"] = full_data.get("messages", [])
                full_sessions.append(entry)

        dump = {
            "long_term_facts": self.long_term_facts,
            "sessions": full_sessions,
            "exported_at": datetime.now(timezone.utc).isoformat(),
        }
        self._atomic_write_json(Path(export_path), dump)

    def import_memory(self, import_path: Path | str) -> None:
        with open(import_path, "r", encoding="utf-8") as f:
            dump = json.load(f)
        if not isinstance(dump, dict):
            raise ValueError("Invalid memory export format: root JSON must be an object.")

        if "long_term_facts" in dump:
            facts = dump["long_term_facts"]
            if not isinstance(facts, dict):
                raise ValueError("Invalid memory export format: 'long_term_facts' must be an object.")
            candidate = dict(self.long_term_facts)
            for k, v in facts.items():
                clean_k = str(k).strip()
                if clean_k and v is not None:
                    candidate[clean_k] = v
            self._save_long_term(candidate)
            self.long_term_facts = candidate

        if "sessions" in dump and isinstance(dump["sessions"], list):
            for sess in dump["sessions"]:
                if isinstance(sess, dict) and isinstance(sess.get("messages"), list):
                    sid = str(sess.get("session_id") or "").strip()
                    target = self._safe_session_path(sid)
                    if not target:
                        sid = f"session_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:4]}"
                        target = self.conv_dir / f"{sid}.json"
                    payload = {
                        "session_id": sid,
                        "title": str(sess.get("title", "Imported Session")),
                        "saved_at": str(sess.get("saved_at", datetime.now(timezone.utc).isoformat())),
                        "messages": sess["messages"],
                    }
                    self._atomic_write_json(target, payload)

    def clear_all_memory(self) -> None:
        """Deletes all user memory completely."""
        self.short_term.clear()
        self.long_term_facts.clear()
        if self.profile_file.exists():
            self.profile_file.unlink()
        for p in self.conv_dir.glob("*.json"):
            p.unlink()
