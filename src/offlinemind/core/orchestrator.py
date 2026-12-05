"""Central Assistant Orchestrator coordinating Router, Local LLM, Memory, RAG, Web Search, and Tools."""

from __future__ import annotations
import json
import logging
import re
from pathlib import Path
from typing import Callable, Iterator, List, Optional, Dict, Any

from offlinemind.config import DATA_DIR, ENABLE_BACKGROUND_HARVESTER
from offlinemind.llm.model_manager import ModelManager
from offlinemind.web.internet_manager import InternetManager, InternetState
from offlinemind.web.normalizer import QueryNormalizer
from offlinemind.web.search import WebSearchProvider, DuckDuckGoSearchProvider, SearchResultItem
from offlinemind.web.router import QueryRouter, RouteIntent, RouteTarget
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.memory.memory_manager import MemoryManager, MemoryImportance
from offlinemind.tools.base import ToolResult
from offlinemind.tools.manager import ToolManager
from offlinemind.core.knowledge_engine import KnowledgeEngine
from offlinemind.core.context_manager import ContextManager
from offlinemind.core.query_analyzer import QueryAnalyzer, QueryIntent
from offlinemind.core.planner import TaskPlanner, TaskPlan, PlanStep
from offlinemind.core.agent_loop import AgentExecutor
from offlinemind.core.verifier import ResponseVerifier
from offlinemind.security.guardrails import PromptSanitizer, TrustLevel
from offlinemind.updates.background_harvester import BackgroundKnowledgeHarvester

logger = logging.getLogger(__name__)


class AssistantOrchestrator:
    """End-to-end intelligence engine uniting offline-first local reasoning with on-demand web search."""

    def __init__(
        self,
        model_manager: Optional[ModelManager] = None,
        internet_manager: Optional[InternetManager] = None,
        search_provider: Optional[WebSearchProvider] = None,
        vector_store: Optional[LocalVectorStore] = None,
        memory_manager: Optional[MemoryManager] = None,
        tool_manager: Optional[ToolManager] = None,
        knowledge_engine: Optional[KnowledgeEngine] = None,
        web_search_enabled: bool = True,
        enable_background_harvester: bool = ENABLE_BACKGROUND_HARVESTER,
        confirmation_callback: Optional[Callable[[str], bool]] = None,
    ):
        self.model_mgr = model_manager or ModelManager()
        self.net_mgr = internet_manager or InternetManager()
        self.net_mgr.start()
        self.search_prov = search_provider or DuckDuckGoSearchProvider()
        self.vector_store = vector_store or LocalVectorStore(DATA_DIR / "vector_db.db")
        self.memory_mgr = memory_manager or MemoryManager(DATA_DIR / "memory")
        self.tool_mgr = tool_manager or ToolManager(strict_tokens=True)
        if hasattr(self.tool_mgr, "strict_tokens") and not self.tool_mgr.strict_tokens:
            self.tool_mgr.strict_tokens = True
        self.ke = knowledge_engine
        self.web_search_enabled = web_search_enabled
        self.confirmation_callback = confirmation_callback
        self._rate_limit_notice_shown = False
        self.context_mgr = ContextManager()
        exec_cb = (
            (lambda _step, prompt: bool(confirmation_callback(prompt)))
            if confirmation_callback is not None
            else None
        )
        self.agent_executor = AgentExecutor(tool_manager=self.tool_mgr, confirmation_callback=exec_cb)

        # Background Continuous Self-Updating Harvester (opt-in via config/flag)
        self.harvester = None
        if enable_background_harvester:
            try:
                self.harvester = BackgroundKnowledgeHarvester(
                    internet_manager=self.net_mgr,
                    vector_store=self.vector_store,
                    search_provider=self.search_prov,
                    knowledge_engine=self.ke,
                    enabled=web_search_enabled,
                )
                self.harvester.start()
            except Exception as e:
                logger.debug("Background harvester initialization skipped: %s", e)

    def set_web_search_enabled(self, enabled: bool) -> None:
        """Updates web search permission across orchestrator and background harvester."""
        self.web_search_enabled = bool(enabled)
        self._rate_limit_notice_shown = False
        if self.harvester is not None and hasattr(self.harvester, "set_enabled"):
            self.harvester.set_enabled(self.web_search_enabled)

    def _auto_cache_web_results(self, topic: str, results: List[SearchResultItem]) -> None:
        """Asynchronously updates local vector database with fresh web search snippets."""
        try:
            import tempfile
            from datetime import datetime, timezone
            for item in results:
                if not item.snippet or len(item.snippet.strip()) < 30:
                    continue
                content = (
                    f"Title: {item.title}\n"
                    f"URL: {item.url}\n"
                    f"Topic: {topic}\n"
                    f"Cached: {datetime.now(timezone.utc).isoformat()}\n\n"
                    f"{item.snippet}"
                )
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
                    tmp.write(content)
                    tmp_p = Path(tmp.name)
                try:
                    self.vector_store.add_document(
                        tmp_p,
                        metadata={
                            "title": item.title,
                            "url": item.url,
                            "topic": topic,
                            "source_type": "auto_cached_web",
                        }
                    )
                finally:
                    if tmp_p.exists():
                        tmp_p.unlink()
        except Exception as e:
            logger.debug("Failed to auto-cache web results: %s", e)

    def _execute_tool_with_confirmation(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        confirmation_callback: Optional[Callable[[str], bool]] = None,
    ) -> ToolResult:
        """Executes a tool safely using Member 3's single-use approval-token workflow."""
        res = self.tool_mgr.execute(tool_name, arguments, user_confirmed=False)
        if not res.requires_confirmation:
            return res

        token = res.approval_token
        prompt = res.confirmation_prompt or f"Approve execution of '{tool_name}'?"
        if not token:
            return ToolResult(success=False, output=None, error=res.error or "Missing approval token.")

        cb = confirmation_callback if confirmation_callback is not None else self.confirmation_callback
        if cb is None:
            self.tool_mgr.reject_approval(token, reason="No confirmation callback provided")
            return ToolResult(
                success=False,
                output=None,
                error=f"Confirmation required ({prompt}), but no confirmation handler is available.",
                requires_confirmation=True,
                confirmation_prompt=prompt,
            )

        try:
            approved = bool(cb(prompt))
        except Exception as cb_err:
            self.tool_mgr.reject_approval(token, reason=f"Confirmation callback exception: {cb_err}")
            return ToolResult(success=False, output=None, error=f"Confirmation callback failed: {cb_err}")

        if not approved:
            self.tool_mgr.reject_approval(token, reason="User rejected confirmation")
            return ToolResult(success=False, output=None, error=f"Operation rejected by user: {prompt}")

        return self.tool_mgr.execute(tool_name, arguments, approval_token=token)

    @staticmethod
    def _is_personal_memory_query(query: str) -> bool:
        """Returns True when the user asks about their own identity, profile, or saved personal notes."""
        q = query.strip().lower()
        personal_patterns = (
            r"\bwho am i\b",
            r"\bwhat(?:'s| is) my name\b",
            r"\bwhat do you know about me\b",
            r"\btell me about me\b",
            r"\bwhat do you remember\b",
            r"\bwhat did i (?:tell|ask) you\b",
            r"\bmy saved memory\b",
            r"\bmy profile\b",
        )
        return any(re.search(pat, q) for pat in personal_patterns)

    @staticmethod
    def _extract_remember_content(query: str) -> Optional[str]:
        """Extracts explicit fact text from 'Remember that ...' / 'Remember: ...' commands."""
        stripped = query.strip()
        match = re.match(r"^remember(?:\s+that\b|\s*:)\s*(.+)$", stripped, flags=re.IGNORECASE)
        if match:
            content = match.group(1).strip()
            return content or None

        generic_match = re.match(r"^remember\s+(.+)$", stripped, flags=re.IGNORECASE)
        if generic_match:
            content = generic_match.group(1).strip()
            # Exclude questions like "remember what I said?"
            if content and not re.match(r"^(?:what|when|where|who|why|how|if|whether)\b", content, flags=re.IGNORECASE):
                return content
        return None

    @staticmethod
    def _should_use_rag(
        query: str,
        attached_doc_path: Optional[str],
        intent: RouteIntent,
        targets: List[RouteTarget],
        known_doc_names: Optional[List[str]] = None,
    ) -> bool:
        """Determines whether document retrieval should run without polluting general chat or greetings."""
        if attached_doc_path:
            return True

        q = query.strip().lower()
        if known_doc_names and any(name.lower() in q for name in known_doc_names if name):
            return True

        # Definitional questions ("What is a PDF?") use normal chat rather than document retrieval.
        if re.match(r"^(?:what is|what's|explain|define|how does|tell me about)\s+(?:a|an)?\s*(?:pdf|docx|rag|document|file)\b", q):
            return False

        explicit_doc_patterns = (
            r"\b(?:attached|uploaded|this|the|my|our)\s+(?:document|documents|doc|docs|file|files|pdf|notes|syllabus|handbook|paper|report)\b",
            r"\bsummari[sz]e\s+(?:the\s+|my\s+|this\s+|attached\s+)?(?:document|doc|file|pdf|notes|attachment)\b",
            r"\b(?:in|from|based on|according to)\s+(?:the\s+|my\s+|this\s+)?(?:document|documents|doc|docs|file|pdf|notes|attachment|rag)\b",
            r"\b(?:document|rag)\s+(?:search|context|summary|content)\b",
            r"\bmy\s+attachment\b",
        )
        if any(re.search(pat, q) for pat in explicit_doc_patterns):
            return True

        if intent == RouteIntent.LOCAL_DOCUMENT_REQUIRED and any(
            kw in q for kw in ("syllabus", "handbook", "attached", "uploaded", "my notes", "my document", "my file", "my pdf", "my docx")
        ):
            return True

        return False

    @staticmethod
    def _extract_math_expression(text: str) -> Optional[str]:
        """Extracts a clean mathematical expression from natural-language math requests."""
        cleaned = text.strip().rstrip("?.!").strip()
        lead_patterns = [
            r"^(?:please\s+|kindly\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)+",
            r"^(?:calculate|compute|evaluate|solve|find|tell\s+me)\s+",
            r"^(?:what\s+is|what's|the\s+value\s+of|the\s+result\s+of)\s+",
        ]
        prev = None
        while prev != cleaned:
            prev = cleaned
            for pat in lead_patterns:
                cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE).strip()

        if not cleaned:
            return None
        # Must look like a math expression (numbers/operators or math function call)
        has_math_op = any(op in cleaned for op in ["+", "-", "*", "/", "sqrt(", "sin(", "cos(", "tan(", "log(", "log10(", "exp(", "abs(", "round("])
        if not has_math_op:
            return None
        return cleaned

    def _execute_plan_step(self, step: PlanStep, goal: str = "") -> str:
        """Executes a non-tool planning step using local RAG, KnowledgeEngine, Memory, or Local LLM."""
        context_parts: List[str] = []
        lookup_query = f"{goal} {step.title}".strip() or step.description

        rag_hits = self.vector_store.search_ranked(lookup_query, top_k=2, min_score=0.2)
        if rag_hits:
            snippets = "; ".join(f"{r.doc_name}: {r.text[:160].strip()}" for r in rag_hits)
            context_parts.append(f"RAG Evidence -> {snippets}")

        if self.ke:
            kb_hits = self.ke.search(lookup_query, limit=2)
            facts = [f"{r.fact.entity} {r.fact.attribute}={r.fact.value}" for r in kb_hits if r.score >= 0.5]
            if facts:
                context_parts.append("Verified Facts -> " + "; ".join(facts))

        memories = self.memory_mgr.get_relevant_memories(lookup_query, limit=2)
        if memories:
            context_parts.append("Memory -> " + "; ".join(memories))

        context_summary = " | ".join(context_parts) if context_parts else "No external local context matched."

        if self.model_mgr.active_provider.is_available():
            prompt = (
                f"Goal: {goal}\n"
                f"Step {step.step_id}: {step.title} ({step.action_type})\n"
                f"Objective: {step.description}\n"
                f"Local Context: {context_summary}\n\n"
                "Provide a concise 1-3 sentence result for this step."
            )
            try:
                generated = "".join(
                    self.model_mgr.active_provider.stream_generate(
                        prompt=prompt,
                        system_prompt="Execute one planning step concisely using only grounded local evidence.",
                        temperature=0.3,
                        num_predict=180,
                    )
                ).strip()
                if generated:
                    return generated
            except Exception as e:
                logger.debug("Plan step LLM fallback engaged for step %d: %s", step.step_id, e)

        if context_parts:
            return f"[{step.action_type.capitalize()}] {step.description} ({context_summary})"
        return f"[{step.action_type.capitalize()} / Offline Reasoning] {step.description}"

    def process_query_stream(
        self,
        query: str,
        permit_web: bool = True,
        attached_doc_path: Optional[str] = None,
        confirmation_callback: Optional[Callable[[str], bool]] = None,
    ) -> Iterator[str]:
        """Orchestrates query analysis, retrieval/tools, and yields token stream in real time."""
        # 0. Auto-correct typos and normalize query
        norm_q, corrections = QueryNormalizer.normalize(query)
        clean_q = norm_q.strip()
        if not clean_q:
            return

        if corrections:
            logger.info("Auto-corrected query '%s' -> '%s' (corrections: %s)", query, clean_q, corrections)

        # 1. Short-term memory turn registration & coreference resolution
        recent_turns = self.memory_mgr.get_conversation_context(limit=6)
        resolved_q, resolutions = self.context_mgr.resolve_references(clean_q, recent_turns)
        self.memory_mgr.add_turn("user", clean_q)

        # Fast-path for simple greetings / courtesies (<1ms latency)
        greeting_key = re.sub(r"[^\w\s]", "", clean_q.lower()).strip()
        if greeting_key in {"hi", "hii", "hello", "hey", "hi there", "hello there"}:
            reply = "Hello! I'm OfflineMind. How can I help you today?"
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return
        if greeting_key in {"thanks", "thank you", "thx", "ty"}:
            reply = "You're welcome! Let me know if you need anything else."
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return
        if greeting_key in {"bye", "goodbye", "see you"}:
            reply = "Goodbye! Have a great day."
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        # 2. Check for explicit memory commands or automatic worthy facts
        remember_content = self._extract_remember_content(clean_q)
        if remember_content is not None:
            existing_facts = self.memory_mgr.get_all_facts()
            imp, sem_key, sem_val = MemoryManager.classify_statement(remember_content)
            if imp in {MemoryImportance.USEFUL, MemoryImportance.IMPORTANT, MemoryImportance.LONG_TERM} and sem_key and sem_val:
                key = sem_key
                val_to_store = sem_val
            else:
                norm_new = " ".join(remember_content.lower().split()).rstrip(".")
                dup_key = next(
                    (
                        k for k, v in existing_facts.items()
                        if " ".join(str(v).lower().split()).rstrip(".") == norm_new
                    ),
                    None,
                )
                if dup_key is not None:
                    key = dup_key
                else:
                    idx = len(existing_facts) + 1
                    while f"note_{idx}" in existing_facts:
                        idx += 1
                    key = f"note_{idx}"
                val_to_store = remember_content

            saved = self.memory_mgr.remember_fact(key, val_to_store)
            persisted = saved and (key in self.memory_mgr.get_all_facts())
            if persisted:
                reply = f"I have committed this to my local long-term memory: \"{val_to_store}\""
            elif not getattr(self.memory_mgr, "is_enabled", True):
                reply = "Could not save to memory because local memory is currently disabled."
            else:
                reply = "I tried to save that to local long-term memory, but the save operation did not succeed."
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return
        else:
            self.memory_mgr.auto_ingest_if_worthy(clean_q)

        # 3. Deep Query Understanding & Routing Analysis
        analysis = QueryAnalyzer.analyze(resolved_q, has_attached_docs=bool(attached_doc_path))
        targets = QueryRouter.route_multi(resolved_q, has_attached_docs=bool(attached_doc_path))
        intent, reason = QueryRouter.route(resolved_q, has_attached_docs=bool(attached_doc_path))
        logger.info("Analyzed query '%s' -> Intent: %s | Multi-Route: %s", clean_q, analysis.intent.value, [t.value for t in targets])

        # 4. Multi-step Planning & Execution Loop
        active_cb = confirmation_callback if confirmation_callback is not None else self.confirmation_callback
        if analysis.planning_required or RouteTarget.PLANNER in targets:
            llm_prov = getattr(self.llm_client, "provider", None) if getattr(self, "llm_client", None) else None
            plan = TaskPlanner.create_plan_for_goal(clean_q, llm_provider=llm_prov)
            if not getattr(plan, "is_executable", True):
                reply = plan.render_markdown()
                self.memory_mgr.add_turn("assistant", reply)
                yield reply
                return
            step_cb = (lambda _step, prompt: bool(active_cb(prompt))) if active_cb is not None else None
            full_plan_text = ""
            for update in self.agent_executor.execute_plan_stream(
                plan,
                custom_action_handler=lambda step: self._execute_plan_step(step, goal=clean_q),
                confirmation_callback=step_cb,
            ):
                full_plan_text += update
                yield update
            self.memory_mgr.add_turn("assistant", full_plan_text)
            return

        # 5. Handle Tools (Time, Application Launcher, File Tools, System Diagnostics, Calculator)
        clean_q_lower = clean_q.lower()
        if any(term in clean_q_lower for term in ["what time is it", "current time", "what is the time"]):
            res = self._execute_tool_with_confirmation("time_tool", {}, active_cb)
            if res.success:
                reply = f"**Current Time:** {res.output['local_time']} ({res.output['weekday']})"
                self.memory_mgr.add_turn("assistant", reply)
                yield reply
                return

        app_match = re.search(r"\b(open|launch|start)\s+(notepad|calculator|calc|chrome|edge|browser|explorer)\b", clean_q_lower)
        if app_match:
            app_target = app_match.group(2)
            res = self._execute_tool_with_confirmation("app_launcher", {"app_name": app_target}, active_cb)
            reply = f"**Application Launcher:** {res.output}" if res.success else f"**Application Launcher Notice:** {res.error}"
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        delete_match = re.search(r"\bdelete\s+file\s+[\"']?([^\"'\n]+)[\"']?", clean_q, re.IGNORECASE)
        if delete_match:
            target_path = delete_match.group(1).strip()
            res = self._execute_tool_with_confirmation("delete_file", {"path": target_path}, active_cb)
            reply = f"**File Deleted:** {res.output}" if res.success else f"🛡️ **[Security / Approval Notice]:** {res.error}"
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        write_match = (
            re.search(r"\b(?:write|save)\s+[\"']([^\"']*)[\"']\s+to\s+file\s+[\"']?([^\"'\n]+)[\"']?", clean_q, re.IGNORECASE)
            or re.search(r"\bwrite\s+file\s+[\"']?([^\"'\n:]+)[\"']?\s*(?::|with\s+content)\s*(.+)$", clean_q, re.IGNORECASE)
        )
        if write_match:
            if clean_q_lower.startswith("write \"") or clean_q_lower.startswith("write '") or " to file " in clean_q_lower:
                content, target_path = write_match.group(1), write_match.group(2).strip()
            else:
                target_path, content = write_match.group(1).strip(), write_match.group(2)
            res = self._execute_tool_with_confirmation("write_file", {"path": target_path, "content": content}, active_cb)
            reply = f"**File Saved:** {res.output}" if res.success else f"🛡️ **[Security / Approval Notice]:** {res.error}"
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        read_match = re.search(r"\bread\s+file\s+[\"']?([^\"'\n]+)[\"']?", clean_q, re.IGNORECASE)
        if read_match:
            target_path = read_match.group(1).strip()
            res = self._execute_tool_with_confirmation("read_file", {"path": target_path}, active_cb)
            if res.success:
                reply = f"**File Contents (`{target_path}`):**\n```\n{str(res.output)[:1500]}\n```"
            else:
                reply = f"🛡️ **[Security / File Notice]:** {res.error}"
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if intent == RouteIntent.TOOL_REQUIRED or RouteTarget.TOOL in targets or "calculator" in analysis.tools_required:
            if any(term in clean_q_lower for term in ["system info", "disk space", "specs"]):
                res = self._execute_tool_with_confirmation("system_info", {}, active_cb)
                if res.success:
                    reply = (
                        f"**System Diagnostics (Offline):**\n"
                        f"- OS: {res.output['os']} {res.output['os_release']} ({res.output['architecture']})\n"
                        f"- Disk Storage: {res.output['disk_free_gb']} GB free out of {res.output['disk_total_gb']} GB ({res.output['disk_used_percent']}% used)\n"
                        f"- Python Runtime: {res.output['python_version']}"
                    )
                else:
                    reply = f"Tool Error: {res.error}"
                self.memory_mgr.add_turn("assistant", reply)
                yield reply
                return

            expr = self._extract_math_expression(clean_q)
            if expr is not None:
                res = self._execute_tool_with_confirmation("calculator", {"expression": expr}, active_cb)
                if res.success:
                    reply = f"**Calculation Result:** `{expr}` = **{res.output}**"
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return
                elif "calculator" in analysis.tools_required or clean_q_lower.startswith(("calculate", "compute", "evaluate")):
                    reply = f"**Calculation Error:** {res.error}"
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return

        # 6. Handle Document RAG (Strictly scoped: only when attached or explicitly requested)
        is_personal_query = self._is_personal_memory_query(clean_q)
        stored_docs = self.vector_store.list_documents()
        known_doc_names = [d.get("name", "") for d in stored_docs if d.get("name")]
        rag_requested = self._should_use_rag(
            clean_q,
            attached_doc_path,
            intent,
            targets,
            known_doc_names=known_doc_names,
        )
        rag_context = ""
        rag_citations: List[str] = []
        if rag_requested:
            rag_results = []
            attached_doc_id: Optional[str] = None
            attached_doc_name: Optional[str] = None

            if attached_doc_path:
                att_path = Path(attached_doc_path)
                attached_doc_name = att_path.name
                if att_path.is_file():
                    resolved_att = str(att_path.resolve())
                    for existing_doc in stored_docs:
                        if str(existing_doc.get("path", "")).lower() == resolved_att.lower() or existing_doc.get("name") == attached_doc_name:
                            attached_doc_id = existing_doc.get("doc_id")
                            break
                    if not attached_doc_id:
                        try:
                            attached_doc_id = self.vector_store.add_document(att_path)
                        except Exception as exc:
                            logger.warning("Failed to ingest attached document %s: %s", attached_doc_path, exc)

                    if attached_doc_id:
                        ranked_all = self.vector_store.search_ranked(resolved_q, top_k=4, min_score=0.18)
                        rag_results = [r for r in ranked_all if r.doc_id == attached_doc_id]
                        if not rag_results:
                            rag_results = self.vector_store.get_chunks_for_document(attached_doc_id, limit=4)
                else:
                    reply = f"I couldn't find the attached file (`{attached_doc_path}`). Please check the file path and attach a valid document."
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return
            else:
                asks_for_attached = bool(re.search(r"\battached\s+(?:document|doc|file|pdf|notes)\b", clean_q.lower()))
                if asks_for_attached:
                    if stored_docs:
                        names = ", ".join(d["name"] for d in stored_docs[:3])
                        reply = (
                            "No document is currently attached to this message, so I cannot read an attached file.\n\n"
                            f"You do have uploaded documents in your library ({names}). "
                            "Please attach a file using the attachment button (📎) or ask about one of those uploaded documents by name."
                        )
                    else:
                        reply = (
                            "No document is currently attached or uploaded yet. "
                            "Please attach a file using the paperclip button (📎) or upload one in the Documents (RAG) view, and I will gladly read and summarize it."
                        )
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return

                if not stored_docs:
                    reply = (
                        "I couldn't find any uploaded or attached documents in your local library yet. "
                        "Please attach a document or upload one in the Documents (RAG) view first."
                    )
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return

                named_doc = next(
                    (d for d in stored_docs if d.get("name") and d["name"].lower() in clean_q.lower()),
                    None,
                )
                if named_doc:
                    ranked_all = self.vector_store.search_ranked(resolved_q, top_k=4, min_score=0.18)
                    rag_results = [r for r in ranked_all if r.doc_id == named_doc["doc_id"]]
                    if not rag_results:
                        rag_results = self.vector_store.get_chunks_for_document(named_doc["doc_id"], limit=4)
                else:
                    rag_results = self.vector_store.search_ranked(resolved_q, top_k=3, min_score=0.22)
                    if not rag_results and any(w in clean_q.lower() for w in ("summarize", "summarise", "overview", "summary")):
                        latest_doc = stored_docs[0]
                        rag_results = self.vector_store.get_chunks_for_document(latest_doc["doc_id"], limit=4)

                if not rag_results:
                    doc_names = ", ".join(d["name"] for d in stored_docs[:4])
                    reply = (
                        f"I searched your uploaded documents ({doc_names}), but couldn't find relevant content matching your question.\n\n"
                        "Try asking a more specific question about one of those files or upload the document you want me to check."
                    )
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return

            if rag_results:
                rag_context = PromptSanitizer.wrap_with_trust_boundary(
                    LocalVectorStore.format_evidence_provenance(rag_results),
                    TrustLevel.LOCAL_DOCUMENTS,
                    "Local Document Context",
                )
                seen_docs: set[str] = set()
                for r in rag_results:
                    if r.doc_name not in seen_docs:
                        seen_docs.add(r.doc_name)
                        rag_citations.append(r.doc_name)

        # 7. Handle Web Search
        web_context = ""
        web_citations: List[SearchResultItem] = []
        web_attempted = False
        if (intent == RouteIntent.WEB_REQUIRED or RouteTarget.WEB in targets) and self.web_search_enabled and permit_web:
            if not self.net_mgr.is_online():
                offline_warning = (
                    "[Offline Mode Notice]: You asked for current information, but your device is currently offline "
                    "or internet access is disabled. I cannot verify today's information without an active connection.\n\n"
                    "Here is what I can tell you from my offline knowledge and reasoning:\n\n"
                )
                yield offline_warning
            else:
                web_attempted = True
                search_query = resolved_q
                if len(search_query.split()) <= 4:
                    for t in reversed(recent_turns):
                        content = t.get("content", "") if isinstance(t, dict) else getattr(t, "content", "")
                        for entity in ["Google", "Microsoft", "Apple", "Amazon", "Tesla", "OpenAI", "Meta", "Nvidia", "Alphabet", "India", "USA", "France", "UK"]:
                            if entity.lower() in content.lower() and entity.lower() not in search_query.lower():
                                search_query = f"{search_query} {entity}"
                                break
                        if search_query != resolved_q:
                            break

                logger.info("Executing real-time web search for query: %s", search_query)
                was_rate_limited = bool(getattr(self.search_prov, "is_rate_limited", lambda: False)())
                if not was_rate_limited:
                    self._rate_limit_notice_shown = False
                results = self.search_prov.search(search_query, max_results=3)
                if results:
                    self._rate_limit_notice_shown = False
                    web_citations = results
                    raw_snippets = "\n\n".join([f"Source [{i+1}] ({r.title} - {r.url}):\n{r.snippet}" for i, r in enumerate(results)])
                    web_context = PromptSanitizer.wrap_with_trust_boundary(raw_snippets, TrustLevel.WEB_CONTENT, "Real-Time Web Results")
                    import threading
                    threading.Thread(target=self._auto_cache_web_results, args=(search_query, results), daemon=True).start()
                else:
                    search_notice = getattr(self.search_prov, "last_status_message", None)
                    if search_notice:
                        is_rate_limit = bool(getattr(self.search_prov, "is_rate_limited", lambda: False)()) or (
                            "202" in search_notice or "rate" in search_notice.lower() or "paused" in search_notice.lower()
                        )
                        if is_rate_limit:
                            if not self._rate_limit_notice_shown:
                                self._rate_limit_notice_shown = True
                                yield f"[Web Search Notice]: {search_notice}\n\n"
                        else:
                            yield f"[Web Search Notice]: {search_notice}\n\n"

        # Proactive web intelligence: skip if already attempted, personal/RAG query, or in cooldown
        if (
            not web_attempted
            and not web_context
            and not is_personal_query
            and not rag_requested
            and self.web_search_enabled
            and permit_web
            and self.net_mgr.is_online()
            and not getattr(self.search_prov, "is_rate_limited", lambda: False)()
        ):
            post_2023_signals = [
                "deepseek", "grok", "gemini", "claude", "copilot", "qwen", "mistral",
                "2024", "2025", "2026", "iphone", "release", "version", "update", "newest",
                "latest", "today", "yesterday", "current", "recent", "who won",
                "news", "price", "what happened to"
            ]
            clean_lower = clean_q.lower()
            if any(sig in clean_lower for sig in post_2023_signals) and not any(kw in clean_lower for kw in ["calculate", "system info", "what time is it"]):
                try:
                    logger.info("Proactively fetching real-time web intelligence for: %s", resolved_q)
                    results = self.search_prov.search(resolved_q, max_results=3)
                    if results:
                        web_citations = results
                        raw_snippets = "\n\n".join([f"Source [{i+1}] ({r.title} - {r.url}):\n{r.snippet}" for i, r in enumerate(results)])
                        web_context = PromptSanitizer.wrap_with_trust_boundary(raw_snippets, TrustLevel.WEB_CONTENT, "Real-Time Web Results")
                        import threading
                        threading.Thread(target=self._auto_cache_web_results, args=(resolved_q, results), daemon=True).start()
                except Exception as e:
                    logger.debug("Proactive web search error: %s", e)

        # 7. Check verified local facts from KnowledgeEngine only for specific local KB queries
        verified_facts_str = ""
        if self.ke and not is_personal_query and not rag_context and intent != RouteIntent.WEB_REQUIRED:
            fact_results = self.ke.search(clean_q, limit=2)
            if fact_results:
                q_low = clean_q.lower()
                is_local_kb_ask = bool(
                    re.search(
                        r"\b(?:my|our|the|this)\s+(?:college|university|campus|library|department|hostel|wifi|syllabus|handbook|semester)\b",
                        q_low,
                    )
                    or re.search(
                        r"\b(?:college|university|library|campus|registrar|dean|principal)\s+(?:name|hours|timing|timings|location|policy|fee|fees)\b",
                        q_low,
                    )
                )
                facts_list = []
                for r in fact_results:
                    entity_l = (r.fact.entity or "").strip().lower()
                    attr_l = (r.fact.attribute or "").strip().lower()
                    exact_entity_attr = bool(entity_l and attr_l and entity_l in q_low and attr_l in q_low)
                    if r.score >= 0.85 and (is_local_kb_ask or exact_entity_attr):
                        facts_list.append(f"- {r.fact.entity} {r.fact.attribute}: {r.fact.value}")
                if facts_list:
                    verified_facts_str = "\n".join(facts_list)

        # 8. Build Natural, Offline-First Prompt for Local LLM Inference
        system_prompt = (
            "You are OfflineMind, a helpful, private, offline-first local AI assistant.\n"
            "Guidelines:\n"
            "- Respond warmly, naturally, and directly to the user's question without robotic disclaimers (avoid phrases like 'As an AI, I don't have feelings').\n"
            "- For casual greetings (such as 'Hi, how are you?'), give a brief friendly reply and ask how you can help.\n"
            "- Use simple, clear language and include a brief everyday example or concise bullet points when explaining concepts.\n"
            "- Keep answers focused and concise; never invent sources, current live facts, personal details, or uncertain comparisons/statistics.\n"
            "- Stay strictly within the question's scope (e.g., if asked about Earth, focus on Earth—not stars or space).\n"
            "- If a question can be interpreted in more than one way (such as natural surface vs. Earth's core vs. human-made lab experiments), give a concise direct answer covering the main meaning(s) and ask one short clarifying question.\n"
            "- Admit honestly when you do not know something or when no saved personal memory exists, and do not claim cloud-scale capabilities.\n"
            "- When Document Context is provided, summarize or answer naturally in your own words, clearly separating document-supported points from general background knowledge, and never echo raw system or trust-boundary headers."
        )

        user_prompt_sections = []

        recent_turns = self.memory_mgr.get_conversation_context(limit=6)
        if len(recent_turns) > 1 and not attached_doc_path:
            history_lines = []
            for t in recent_turns[:-1]:
                role = (t.get("role", "user") if isinstance(t, dict) else t.role).capitalize()
                content = (t.get("content", "") if isinstance(t, dict) else t.content).strip()
                if len(content) > 240:
                    content = content[:237].rstrip() + "..."
                history_lines.append(f"{role}: {content}")
            if history_lines:
                user_prompt_sections.append("RECENT CONVERSATION (Background only; answer the latest USER MESSAGE):\n" + "\n".join(history_lines))

        if verified_facts_str:
            user_prompt_sections.append(f"VERIFIED LOCAL KNOWLEDGE:\n{verified_facts_str}")
        if rag_context:
            user_prompt_sections.append(
                "LOCAL DOCUMENT CONTEXT (Answer or summarize clearly from this text; distinguish document facts from general knowledge, and say if the answer is not in the document):\n"
                f"{rag_context}"
            )
        if web_context:
            user_prompt_sections.append(f"REAL-TIME WEB SEARCH RESULTS:\n{web_context}")

        if is_personal_query:
            all_facts = self.memory_mgr.get_all_facts()
            if all_facts:
                mem_lines = [f"- {k.replace('_', ' ')}: {v}" for k, v in all_facts.items()]
                user_prompt_sections.append(
                    "SAVED USER MEMORY (Answer strictly using these saved facts; if identity/name is not listed, say so and do not invent personal details):\n"
                    + "\n".join(mem_lines)
                )
            else:
                user_prompt_sections.append(
                    "SAVED USER MEMORY: None recorded yet.\n"
                    "INSTRUCTION: State clearly and politely that no personal information has been saved in memory yet, "
                    "do not guess or invent any name or personal details, and invite them to save details with 'Remember that ...' if they wish."
                )
        else:
            relevant_mem = self.memory_mgr.get_relevant_memories(clean_q, limit=3)
            if relevant_mem:
                user_prompt_sections.append("RELEVANT USER MEMORY:\n" + "\n".join([f"- {m}" for m in relevant_mem]))

        user_prompt_sections.append(f"USER MESSAGE: {clean_q}\n\nASSISTANT RESPONSE:")
        final_prompt = "\n\n".join(user_prompt_sections)

        # 9. Stream from Local LLM Provider
        full_response_text = ""
        has_grounding = bool(web_context or rag_context or verified_facts_str)
        if self.model_mgr.active_provider.is_available():
            try:
                for token in self.model_mgr.active_provider.stream_generate(
                    prompt=final_prompt,
                    system_prompt=system_prompt,
                    temperature=0.2 if has_grounding else 0.25,
                    num_predict=320 if has_grounding else 260,
                    repeat_penalty=1.15,
                ):
                    full_response_text += token
                    yield token
            except Exception as e:
                logger.warning("Local LLM stream interrupted: %s", e)
                fallback = f"\n[Model connection error: {e}]"
                yield fallback
                full_response_text += fallback
        else:
            # Fallback when no local model daemon is active or no models are installed
            provider_err = getattr(self.model_mgr.active_provider, "last_error", None)
            if provider_err and "no local models" in provider_err.lower():
                fallback = f"[Notice]: {provider_err}"
            else:
                fallback = (
                    "[Notice]: Local model daemon is currently not running.\n"
                    "Please start Ollama (`ollama serve`) or launch OfflineMind using `OfflineMind_Launcher.bat`."
                )
            yield fallback
            full_response_text = fallback

        # 10. Append Citations & Provenance Footnotes
        footnotes = []
        if web_citations:
            sources_txt = "\n".join([f"- [{i+1}] [{c.title}]({c.url})" for i, c in enumerate(web_citations)])
            footnotes.append(f"\n\n**Web Sources:**\n{sources_txt}")
        if rag_citations:
            docs_txt = ", ".join(rag_citations)
            footnotes.append(f"\n\n**Document Context:** {docs_txt}")

        for fn in footnotes:
            yield fn
            full_response_text += fn

        # 11. Run Verification Layer (Checks grounding and flags contradictions)
        verif = ResponseVerifier.verify_response(
            query=clean_q,
            response_text=full_response_text,
            is_online=self.net_mgr.is_online(),
            web_used=bool(web_context),
            rag_used=bool(rag_context),
            tool_used=False,
        )
        if not verif.is_reliable():
            logger.warning("Response verification issue detected: %s", verif.issues)

        # Record assistant answer in short-term memory
        self.memory_mgr.add_turn("assistant", full_response_text)
