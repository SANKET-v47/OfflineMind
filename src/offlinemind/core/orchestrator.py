"""Central Assistant Orchestrator coordinating Router, Local LLM, Memory, RAG, Web Search, and Tools."""

from __future__ import annotations
import json
import logging
import re
from pathlib import Path
from typing import Iterator, List, Optional, Dict, Any

from offlinemind.config import DATA_DIR
from offlinemind.llm.model_manager import ModelManager
from offlinemind.web.internet_manager import InternetManager, InternetState
from offlinemind.web.normalizer import QueryNormalizer
from offlinemind.web.search import WebSearchProvider, DuckDuckGoSearchProvider, SearchResultItem
from offlinemind.web.router import QueryRouter, RouteIntent, RouteTarget
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.memory.memory_manager import MemoryManager, MemoryImportance
from offlinemind.tools.manager import ToolManager
from offlinemind.core.knowledge_engine import KnowledgeEngine
from offlinemind.core.context_manager import ContextManager
from offlinemind.core.query_analyzer import QueryAnalyzer, QueryIntent
from offlinemind.core.planner import TaskPlanner, TaskPlan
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
        enable_background_harvester: bool = True,
    ):
        self.model_mgr = model_manager or ModelManager()
        self.net_mgr = internet_manager or InternetManager()
        self.net_mgr.start()
        self.search_prov = search_provider or DuckDuckGoSearchProvider()
        self.vector_store = vector_store or LocalVectorStore(DATA_DIR / "vector_db.db")
        self.memory_mgr = memory_manager or MemoryManager(DATA_DIR / "memory")
        self.tool_mgr = tool_manager or ToolManager()
        self.ke = knowledge_engine
        self.web_search_enabled = web_search_enabled
        self.context_mgr = ContextManager()
        self.agent_executor = AgentExecutor(tool_manager=self.tool_mgr)

        # Background Continuous Self-Updating Harvester
        self.harvester = None
        if enable_background_harvester:
            try:
                self.harvester = BackgroundKnowledgeHarvester(
                    internet_manager=self.net_mgr,
                    vector_store=self.vector_store,
                    search_provider=self.search_prov,
                    knowledge_engine=self.ke,
                )
                self.harvester.start()
            except Exception as e:
                logger.debug("Background harvester initialization skipped: %s", e)

    def _auto_cache_web_results(self, topic: str, results: List[SearchResultItem]) -> None:
        """Asynchronously updates local vector database with fresh web search snippets."""
        try:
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
                doc_title = f"WebCache: {(item.title or topic)[:60].strip()}"
                self.vector_store.add_text(
                    text=content,
                    doc_name=doc_title,
                    source_path=item.url,
                    extension=".txt",
                    metadata={
                        "title": item.title,
                        "url": item.url,
                        "topic": topic,
                        "source_type": "auto_cached_web",
                    },
                )
        except Exception as e:
            logger.debug("Failed to auto-cache web results: %s", e)

    @staticmethod
    def _next_note_key(facts: Dict[str, Any]) -> str:
        """Generates a collision-free note_<N> key even after prior deletions."""
        max_n = 0
        for k in facts.keys():
            m = re.fullmatch(r"note_(\d+)", str(k))
            if m:
                max_n = max(max_n, int(m.group(1)))
        return f"note_{max_n + 1}"

    def process_query_stream(
        self,
        query: str,
        permit_web: bool = True,
        attached_doc_path: Optional[str] = None,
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

        # 2. Check for explicit memory commands or automatic worthy facts
        rem_match = re.match(r"^(?:remember that|remember:)\s*(.*)$", clean_q, re.IGNORECASE)
        if rem_match:
            content = rem_match.group(1).strip()
            if not content:
                reply = "[Memory Notice] Please specify what you would like me to remember."
                self.memory_mgr.add_turn("assistant", reply)
                yield reply
                return
            existing_facts = self.memory_mgr.get_all_facts()
            duplicate = any(str(v).strip().lower() == content.lower() for v in existing_facts.values())
            if duplicate:
                reply = f"[Memory Already Saved] I already remember: '{content}'"
            else:
                key = self._next_note_key(existing_facts)
                self.memory_mgr.remember_fact(key, content)
                reply = f"[Memory Saved] I have committed this to my local long-term memory: '{content}'"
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
        if analysis.planning_required or RouteTarget.PLANNER in targets:
            plan = TaskPlanner.create_plan_for_goal(clean_q)
            full_plan_text = ""
            for update in self.agent_executor.execute_plan_stream(plan):
                full_plan_text += update
                yield update
            self.memory_mgr.add_turn("assistant", full_plan_text)
            return

        # 5. Handle Tools (Windows Device Controls, Android Companion, System Diagnostics, Calculator)
        clean_q_lower = clean_q.lower()

        def _reply_from_tool(res: Any, title: str) -> str:
            if res.blocked:
                return f"🛡️ **[Blocked by Security Policy]:** {res.error}"
            if res.requires_confirmation:
                req_id = getattr(res, "approval_request_id", None)
                suffix = f" (Request ID: `{req_id}` — approve in Devices & Security Dashboard)" if req_id else ""
                return f"⚠️ **[Approval Required]:** {res.confirmation_prompt}{suffix}"
            if res.success:
                return f"**{title}:** {res.output}"
            return f"**{title} Notice:** {res.error}"

        # 5A. Android Companion Routing
        if any(tag in clean_q_lower for tag in ["on android", "on my phone", "my phone", "android "]):
            if any(w in clean_q_lower for w in ["battery", "status", "storage"]):
                res = self.tool_mgr.execute("android_status", {})
                reply = _reply_from_tool(res, "Android Status")
            elif "notify" in clean_q_lower or "notification" in clean_q_lower:
                msg = re.sub(r".*?(?:notify|notification)\s*(?:me|phone)?\s*(?:with|saying|:)?\s*", "", clean_q, flags=re.IGNORECASE).strip() or clean_q
                res = self.tool_mgr.execute("android_notify", {"title": "OfflineMind", "message": msg})
                reply = _reply_from_tool(res, "Android Notification")
            elif "settings" in clean_q_lower:
                m_set = re.search(r"settings\s+([a-zA-Z]+)", clean_q_lower)
                screen = m_set.group(1) if m_set else "wifi"
                res = self.tool_mgr.execute("android_open_settings", {"screen": screen})
                reply = _reply_from_tool(res, "Android Settings")
            elif any(w in clean_q_lower for w in ["open ", "launch ", "start "]):
                m_app = re.search(r"\b(?:open|launch|start)\s+([a-zA-Z0-9_.\- ]+?)(?:\s+on\s+(?:android|my phone))?$", clean_q_lower)
                app_target = m_app.group(1).strip() if m_app else ""
                res = self.tool_mgr.execute("android_app_launch", {"app_or_package": app_target})
                reply = _reply_from_tool(res, "Android App Launcher")
            elif "speak" in clean_q_lower or "say " in clean_q_lower:
                txt = re.sub(r".*?(?:speak|say)\s+", "", clean_q, flags=re.IGNORECASE).strip()
                res = self.tool_mgr.execute("android_speak", {"text": txt})
                reply = _reply_from_tool(res, "Android TTS")
            elif "note" in clean_q_lower or "remind" in clean_q_lower:
                res = self.tool_mgr.execute("android_note_reminder", {"title": clean_q, "body": clean_q})
                reply = _reply_from_tool(res, "Android Note")
            else:
                res = self.tool_mgr.execute("android_status", {})
                reply = _reply_from_tool(res, "Android Companion")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        # 5B. Windows Time & Application Controls
        if any(term in clean_q_lower for term in ["what time is it", "current time", "what is the time"]):
            res = self.tool_mgr.execute("time_tool", {})
            if res.success:
                reply = f"**Current Time:** {res.output['local_time']} ({res.output['weekday']})"
                self.memory_mgr.add_turn("assistant", reply)
                yield reply
                return

        if clean_q_lower.startswith(("open website ", "visit website ", "open url ")):
            url_target = clean_q.split(" ", 2)[-1].strip()
            res = self.tool_mgr.execute("win_open_website", {"url": url_target})
            reply = _reply_from_tool(res, "Website Launcher")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if clean_q_lower.startswith("open settings"):
            parts = clean_q_lower.replace("open settings", "").strip() or "display"
            res = self.tool_mgr.execute("win_open_settings", {"page": parts})
            reply = _reply_from_tool(res, "Windows Settings")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        app_match = re.match(r"^(?:open|launch|start)\s+(.+)$", clean_q_lower)
        if app_match and not clean_q_lower.startswith(("open website", "open url", "open settings")):
            app_target = app_match.group(1).strip()
            tool_name = "app_launcher" if app_target in {"notepad", "calculator", "calc", "chrome", "edge", "browser", "explorer"} else "win_app_launch"
            res = self.tool_mgr.execute(tool_name, {"app_name": app_target})
            reply = _reply_from_tool(res, "Application Launcher")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        close_match = re.match(r"^(?:close|kill|terminate)\s+(.+)$", clean_q_lower)
        if close_match:
            res = self.tool_mgr.execute("win_app_close", {"process_name": close_match.group(1).strip()})
            reply = _reply_from_tool(res, "Close Application")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if any(term in clean_q_lower for term in ["running processes", "list processes", "active processes"]):
            res = self.tool_mgr.execute("win_process_list", {})
            reply = _reply_from_tool(res, "Running Processes")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if clean_q_lower.startswith("remind me to "):
            rem_title = clean_q[13:].strip()
            res = self.tool_mgr.execute("win_reminder", {"action": "create", "title": rem_title})
            reply = _reply_from_tool(res, "Reminder Saved")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if "read clipboard" in clean_q_lower or "what is in my clipboard" in clean_q_lower:
            res = self.tool_mgr.execute("win_clipboard", {"action": "read"})
            reply = _reply_from_tool(res, "Clipboard")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if clean_q_lower.startswith("read file "):
            fpath = clean_q[10:].strip().strip('"').strip("'")
            res = self.tool_mgr.execute("read_file", {"path": fpath})
            reply = _reply_from_tool(res, "File Reader")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if clean_q_lower.startswith("delete file "):
            fpath = clean_q[12:].strip().strip('"').strip("'")
            res = self.tool_mgr.execute("delete_file", {"path": fpath})
            reply = _reply_from_tool(res, "Delete File")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if clean_q_lower.startswith("run command "):
            cmd_str = clean_q[12:].strip()
            res = self.tool_mgr.execute("win_terminal_command", {"command": cmd_str})
            reply = _reply_from_tool(res, "Terminal Command")
            self.memory_mgr.add_turn("assistant", reply)
            yield reply
            return

        if intent == RouteIntent.TOOL_REQUIRED or RouteTarget.TOOL in targets:
            if any(term in clean_q_lower for term in ["system info", "disk space", "specs", "battery", "cpu", "ram"]):
                res = self.tool_mgr.execute("win_system_monitor", {})
                if res.success:
                    out = res.output
                    reply = (
                        f"**System Diagnostics (Offline):**\n"
                        f"- OS: {out['os']} ({out['architecture']})\n"
                        f"- CPU: {out['cpu_percent']}% ({out['cpu_cores']} cores) | RAM: {out['ram_available_gb']}/{out['ram_total_gb']} GB free ({out['ram_used_percent']}% used)\n"
                        f"- Disk Storage: {out['disk_free_gb']} GB free out of {out['disk_total_gb']} GB ({out['disk_used_percent']}% used)\n"
                        f"- Battery: {out['battery_percent']}%" if out.get("battery_percent") is not None else
                        f"**System Diagnostics (Offline):**\n"
                        f"- OS: {out['os']} ({out['architecture']})\n"
                        f"- CPU: {out['cpu_percent']}% ({out['cpu_cores']} cores) | RAM: {out['ram_available_gb']}/{out['ram_total_gb']} GB free ({out['ram_used_percent']}% used)\n"
                        f"- Disk Storage: {out['disk_free_gb']} GB free out of {out['disk_total_gb']} GB ({out['disk_used_percent']}% used)"
                    )
                else:
                    reply = _reply_from_tool(res, "System Diagnostics")
                self.memory_mgr.add_turn("assistant", reply)
                yield reply
                return
            elif any(c in clean_q for c in ["+", "*", "/", "sqrt", "sin", "cos"]):
                expr = re.sub(r"[^\d+\-*/().\s\w]", "", clean_q.replace("calculate", "").replace("what is", "").strip())
                res = self.tool_mgr.execute("calculator", {"expression": expr})
                if res.success:
                    reply = f"**Calculation Result:** `{expr}` = **{res.output}**"
                    self.memory_mgr.add_turn("assistant", reply)
                    yield reply
                    return

        # 6. Handle Document RAG (explicit routing, attached document, or implicit local doc search)
        rag_context = ""
        rag_citations: List[str] = []
        rag_not_found = False
        attached_doc_ids: Optional[List[str]] = None

        if attached_doc_path:
            try:
                attached_id = self.vector_store.add_document(attached_doc_path)
                attached_doc_ids = [attached_id]
            except Exception as e:
                err_reply = f"[Document Error] Could not read attached document '{Path(attached_doc_path).name}': {e}"
                self.memory_mgr.add_turn("assistant", err_reply)
                yield err_reply
                return

        explicit_doc_query = bool(
            intent == RouteIntent.LOCAL_DOCUMENT_REQUIRED
            or RouteTarget.RAG in targets
            or attached_doc_path
        )
        has_indexed_docs = bool(self.vector_store.list_documents())

        if explicit_doc_query or has_indexed_docs:
            threshold = 0.22 if explicit_doc_query else 0.28
            rag_results = self.vector_store.search_ranked(
                resolved_q,
                top_k=3,
                min_score=threshold,
                doc_ids=attached_doc_ids,
            )
            if rag_results:
                rag_context = PromptSanitizer.wrap_with_trust_boundary(
                    LocalVectorStore.format_evidence_provenance(rag_results),
                    TrustLevel.LOCAL_DOCUMENTS,
                    "Local Document Context",
                )
                rag_citations = [f"{r.doc_name} (Chunk #{r.chunk_index + 1}, Relevance: {round(r.score, 2)})" for r in rag_results]
            elif explicit_doc_query:
                rag_not_found = True

        # 7. Handle Web Search
        web_context = ""
        web_citations: List[SearchResultItem] = []
        if (intent == RouteIntent.WEB_REQUIRED or RouteTarget.WEB in targets) and self.web_search_enabled and permit_web:
            if not self.net_mgr.is_online():
                offline_warning = (
                    "[Offline Mode Notice]: You asked for current information, but your device is currently offline "
                    "or internet access is disabled. I cannot verify today's information without an active connection.\n\n"
                    "Here is what I can tell you from my offline knowledge and reasoning:\n\n"
                )
                yield offline_warning
            else:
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
                results = self.search_prov.search(search_query, max_results=3)
                if results:
                    web_citations = results
                    raw_snippets = "\n\n".join([f"Source [{i+1}] ({r.title} - {r.url}):\n{r.snippet}" for i, r in enumerate(results)])
                    web_context = PromptSanitizer.wrap_with_trust_boundary(raw_snippets, TrustLevel.WEB_CONTENT, "Real-Time Web Results")
                    import threading
                    threading.Thread(target=self._auto_cache_web_results, args=(search_query, results), daemon=True).start()

        # Proactive web intelligence: when online, fetch live data for questions touching real-world entities or post-2023 topics
        if not web_context and self.web_search_enabled and permit_web and self.net_mgr.is_online():
            post_2023_signals = [
                "deepseek", "grok", "gemini", "claude", "copilot", "qwen", "mistral",
                "2024", "2025", "2026", "iphone", "release", "version", "update", "newest",
                "latest", "today", "yesterday", "current", "recent", "who is", "who won",
                "news", "price", "specs", "tell me about", "what happened to"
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

        # 7. Check verified local facts from KnowledgeEngine (if configured)
        verified_facts_str = ""
        if self.ke:
            fact_results = self.ke.search(clean_q, limit=2)
            if fact_results:
                facts_list = [f"- {r.fact.entity} {r.fact.attribute}: {r.fact.value}" for r in fact_results if r.score >= 0.6]
                if facts_list:
                    verified_facts_str = "\n".join(facts_list)

        # 8. Build Prompt for Local LLM (ChatGPT / Claude / Gemini Persona & Direct Style)
        system_prompt = (
            "You are OfflineMind, a highly intelligent, direct, and concise personal AI assistant like ChatGPT, Claude, and Gemini.\n\n"
            "Communication Rules:\n"
            "1. Answer the user's question directly and accurately in the very first sentence.\n"
            "2. Understand the true meaning and intent of the user's question, resolving pronouns and follow-up context.\n"
            "3. If real-time web search results or document context are provided below, they are your primary source of truth. State the current facts accurately.\n"
            "4. If the user asks about a document and the retrieved document context does not contain the answer (or no relevant passages were found), explicitly say the information is not present in the documents. NEVER invent document facts.\n"
            "5. Give short, high-value, and important answers. Avoid rambling, repeating the question, or unnecessary filler words.\n"
            "6. Use clean formatting: bullet points for lists, bolding for key terms, and short paragraphs.\n"
            "7. The current year is 2026. NEVER claim 'my knowledge cutoff is December 2023' or 'I don't have information after 2023'. Always utilize the verified web intelligence and knowledge base provided below to answer current questions directly.\n"
            "8. Never pretend to have real-time information if offline."
        )

        user_prompt_sections = []
        if verified_facts_str:
            user_prompt_sections.append(
                PromptSanitizer.wrap_with_trust_boundary(
                    verified_facts_str,
                    TrustLevel.MEMORY,
                    "Verified Local Knowledge",
                )
            )
        if rag_context:
            user_prompt_sections.append(f"LOCAL DOCUMENT CONTEXT:\n{rag_context}")
        elif rag_not_found:
            user_prompt_sections.append(
                "LOCAL DOCUMENT CONTEXT:\n"
                "No relevant passages matching this question were found in the indexed local documents. "
                "Inform the user clearly that the documents do not contain this information and do not fabricate an answer."
            )
        if web_context:
            user_prompt_sections.append(f"REAL-TIME WEB SEARCH RESULTS:\n{web_context}")

        relevant_mem = self.memory_mgr.get_relevant_memories(clean_q, limit=3)
        if relevant_mem:
            mem_block = "\n".join([f"- {m}" for m in relevant_mem])
            user_prompt_sections.append(
                PromptSanitizer.wrap_with_trust_boundary(
                    mem_block,
                    TrustLevel.MEMORY,
                    "Relevant User Memory",
                )
            )

        all_turns = self.memory_mgr.get_conversation_context()
        prior_turns = all_turns[:-1] if len(all_turns) > 1 else []
        if len(prior_turns) > 4:
            older_summary = self.context_mgr.summarize_older_turns(prior_turns[:-4])
            if older_summary:
                user_prompt_sections.append(f"PRIOR CONVERSATION SUMMARY:\n{older_summary}")
            recent_window = prior_turns[-4:]
        else:
            recent_window = prior_turns

        if recent_window:
            history_lines = [
                f"{t.get('role', 'user').capitalize()}: {t.get('content', '')}"
                if isinstance(t, dict) else f"{t.role.capitalize()}: {t.content}"
                for t in recent_window
            ]
            if history_lines:
                user_prompt_sections.append("RECENT CONVERSATION:\n" + "\n".join(history_lines))

        user_prompt_sections.append(f"QUESTION: {clean_q}\n\nANSWER (Concise & Direct):")
        final_prompt = "\n\n".join(user_prompt_sections)

        # 9. Stream from Local LLM Provider
        core_response_text = ""
        full_response_text = ""
        if self.model_mgr.active_provider.is_available():
            try:
                for token in self.model_mgr.active_provider.stream_generate(
                    prompt=final_prompt,
                    system_prompt=system_prompt,
                    temperature=0.3 if (web_context or rag_context or verified_facts_str) else 0.45,
                    num_predict=450,
                    repeat_penalty=1.15,
                ):
                    core_response_text += token
                    full_response_text += token
                    yield token
            except Exception as e:
                logger.warning("Local LLM stream interrupted: %s", e)
                fallback = f"\n[Model connection error: {e}]"
                yield fallback
                core_response_text += fallback
                full_response_text += fallback
        else:
            # Fallback when no local model daemon is active
            fallback = (
                "[Notice]: Local model daemon is currently not running.\n"
                "Please run `ollama serve` in PowerShell to activate the local neural model."
            )
            if rag_context:
                fallback += f"\n\n**Retrieved Local Document Excerpts:**\n{LocalVectorStore.format_evidence_provenance(rag_results)}"
            elif rag_not_found:
                fallback += "\n\nNo relevant passages were found in the indexed local documents."
            yield fallback
            core_response_text = fallback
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

        # Record clean assistant answer in short-term memory
        self.memory_mgr.add_turn("assistant", core_response_text or full_response_text)
