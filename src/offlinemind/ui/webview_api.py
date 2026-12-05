"""Restricted, thread-safe Python API bridge exposed to the PyWebView Nebula frontend."""

from __future__ import annotations
import base64
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import platform
import re
import sys
import threading
import tkinter as tk
import uuid
from typing import Any, Callable, Dict, List, Optional

from offlinemind.config import (
    BACKUP_DIR,
    DATA_DIR,
    DB_PATH,
    ENABLE_BACKGROUND_HARVESTER,
    MOCK_SERVER_URL,
    SEED_DATA_PATH,
)
from offlinemind.core.knowledge_engine import KnowledgeEngine
from offlinemind.core.models import Fact
from offlinemind.core.orchestrator import AssistantOrchestrator
from offlinemind.core.planner import PlanCategory, TaskPlan, TaskPlanner
from offlinemind.db.backup import BackupManager
from offlinemind.db.connection import DatabaseManager
from offlinemind.llm.llm_client import LLMService
from offlinemind.memory.memory_manager import MemoryManager
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.sync.sync_engine import SyncEngine
from offlinemind.tools.manager import ToolManager
from offlinemind.tools.system_tools import SystemInfoTool, TimeTool

logger = logging.getLogger(__name__)

ALLOWED_DOC_EXTENSIONS = {".pdf", ".txt", ".md", ".docx", ".py", ".json", ".csv"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB safety cap


class OfflineMindWebAPI:
    """Explicitly scoped backend bridge for OfflineMind's PyWebView UI.

    All internal attributes use a leading underscore so PyWebView only exposes
    the validated public RPC methods listed here.
    """

    def __init__(
        self,
        db_path: Path | str = DB_PATH,
        backup_dir: Path | str = BACKUP_DIR,
        data_dir: Path | str = DATA_DIR,
        seed_path: Path | str = SEED_DATA_PATH,
        llm_service: Optional[LLMService] = None,
        event_listener: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        enable_status_poller: bool = True,
    ):
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._uploads_dir = self._data_dir / "uploads"
        self._uploads_dir.mkdir(parents=True, exist_ok=True)
        self._settings_path = self._data_dir / "ui_settings.json"
        self._seed_path = Path(seed_path)

        self._db = DatabaseManager(Path(db_path))
        self._bm = BackupManager(Path(db_path), Path(backup_dir))
        self._ke = KnowledgeEngine(self._db)
        self._ke.seed_initial_data(self._seed_path)
        self._llm = llm_service or LLMService()

        self._orchestrator = AssistantOrchestrator(
            model_manager=self._llm.model_mgr,
            vector_store=LocalVectorStore(self._data_dir / "vector_db.db"),
            memory_manager=MemoryManager(self._data_dir / "memory"),
            knowledge_engine=self._ke,
            tool_manager=ToolManager(strict_tokens=True, audit_log_path=self._data_dir / "tool_audit.jsonl"),
            web_search_enabled=True,
            enable_background_harvester=ENABLE_BACKGROUND_HARVESTER,
            confirmation_callback=self._request_tool_approval_threadsafe,
        )
        self._monitor = self._orchestrator.net_mgr
        self._sync_engine = SyncEngine(self._db, self._ke, self._bm, self._monitor)
        if not self._sync_engine.list_trusted_sources(active_only=False):
            self._sync_engine.add_trusted_source(
                name="Official University Registrar",
                url=f"{MOCK_SERVER_URL}/api/trusted_feed",
                priority=85,
            )

        self._window: Any = None
        self._event_listener = event_listener
        self._closed = False
        self._lock = threading.RLock()
        self._poller_stop = threading.Event()
        self._stream_stop_event = threading.Event()
        self._is_streaming = False
        self._planner_busy = False
        self._attached_doc_path: Optional[str] = None
        self._current_plan: Optional[TaskPlan] = None
        self._staged_tool_tokens: Dict[str, Dict[str, Any]] = {}
        self._tool_last_results: Dict[str, Dict[str, Any]] = {}
        self._pending_confirmations: Dict[str, Dict[str, Any]] = {}

        self._settings: Dict[str, Any] = {
            "web_search_enabled": True,
            "simulated_offline": False,
            "memory_enabled": True,
            "selected_model": self._llm.model_mgr.active_model,
        }
        self._load_persisted_settings()

        if enable_status_poller:
            self._start_status_poller()

    # ------------------------------------------------------------------
    # Lifecycle & Event Dispatch (Private)
    # ------------------------------------------------------------------
    def _attach_window(self, window: Any) -> None:
        self._window = window

    def _emit(self, event_name: str, payload: Dict[str, Any]) -> None:
        if self._closed:
            return
        if self._event_listener is not None:
            try:
                self._event_listener(event_name, payload)
            except Exception as exc:
                logger.debug("Event listener error for %s: %s", event_name, exc)
        win = self._window
        if win is not None:
            try:
                encoded = json.dumps({"event": event_name, "data": payload}, ensure_ascii=False)
                win.evaluate_js(f"window.__offlinemindDispatch && window.__offlinemindDispatch({encoded});")
            except Exception as exc:
                logger.debug("Window evaluate_js skipped for %s: %s", event_name, exc)

    def _shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._poller_stop.set()
        self._stream_stop_event.set()
        with self._lock:
            for entry in self._pending_confirmations.values():
                entry["approved"] = False
                entry["event"].set()
            self._pending_confirmations.clear()
        try:
            self._monitor.stop()
        except Exception:
            pass
        if getattr(self._orchestrator, "harvester", None):
            try:
                self._orchestrator.harvester.stop()
            except Exception:
                pass
        try:
            self._db.close()
        except Exception:
            pass

    def _load_persisted_settings(self) -> None:
        if self._settings_path.exists():
            try:
                raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if isinstance(raw.get("web_search_enabled"), bool):
                        self._settings["web_search_enabled"] = raw["web_search_enabled"]
                    if isinstance(raw.get("simulated_offline"), bool):
                        self._settings["simulated_offline"] = raw["simulated_offline"]
                    if isinstance(raw.get("memory_enabled"), bool):
                        self._settings["memory_enabled"] = raw["memory_enabled"]
                    if isinstance(raw.get("selected_model"), str) and raw["selected_model"].strip():
                        self._settings["selected_model"] = raw["selected_model"].strip()
            except Exception as exc:
                logger.warning("Failed loading UI settings from %s: %s", self._settings_path, exc)

        self._apply_settings_to_backend()

    def _apply_settings_to_backend(self) -> None:
        self._orchestrator.set_web_search_enabled(bool(self._settings["web_search_enabled"]))
        self._monitor.set_simulated_offline(bool(self._settings["simulated_offline"]))
        self._orchestrator.memory_mgr.is_enabled = bool(self._settings["memory_enabled"])
        desired_model = str(self._settings.get("selected_model") or "").strip()
        if desired_model and desired_model != self._llm.model_mgr.active_model:
            self._llm.model_mgr.switch_model(desired_model)
            self._llm.model = desired_model

    def _save_persisted_settings(self) -> None:
        tmp_path = self._settings_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(self._settings, indent=2), encoding="utf-8")
        tmp_path.replace(self._settings_path)

    def _start_status_poller(self) -> None:
        def _poll() -> None:
            while not self._poller_stop.is_set() and not self._closed:
                try:
                    self._emit("status_update", self._collect_header_status())
                except Exception:
                    pass
                self._poller_stop.wait(3.0)

        threading.Thread(target=_poll, daemon=True, name="NebulaStatusPoller").start()

    def _collect_header_status(self, live_probe: bool = True) -> Dict[str, Any]:
        if live_probe:
            is_online = bool(self._monitor.is_online())
            ollama_ok = bool(self._llm.is_ollama_available())
        else:
            is_online = bool(getattr(self._monitor, "_is_online", False)) and not self._monitor.is_simulated_offline()
            prov = self._llm.model_mgr.active_provider
            ollama_ok = bool(getattr(prov, "_last_avail_result", False)) if getattr(prov, "_last_avail_check", 0.0) > 0 else bool(self._llm.is_ollama_available())
        is_sim = bool(self._monitor.is_simulated_offline())
        doc_count = len(self._orchestrator.vector_store.list_documents())
        mem_count = len(self._orchestrator.memory_mgr.get_all_facts())
        return {
            "active_model": self._llm.model_mgr.active_model,
            "ollama_available": ollama_ok,
            "network_online": is_online,
            "simulated_offline": is_sim,
            "web_search_enabled": bool(self._settings["web_search_enabled"]),
            "memory_enabled": bool(self._orchestrator.memory_mgr.is_enabled),
            "doc_count": doc_count,
            "memory_count": mem_count,
            "attached_doc": self._get_attached_doc_summary(),
        }

    def _trigger_async_status_refresh(self) -> None:
        if self._closed:
            return
        threading.Thread(
            target=lambda: self._emit("status_update", self._collect_header_status(live_probe=True)),
            daemon=True,
            name="NebulaStatusProbe",
        ).start()

    def _get_attached_doc_summary(self) -> Optional[Dict[str, str]]:
        if not self._attached_doc_path:
            return None
        p = Path(self._attached_doc_path)
        return {"name": p.name, "path": str(p)}

    def _request_tool_approval_threadsafe(self, prompt: str) -> bool:
        """Blocks a worker thread cleanly until the frontend resolves the tool confirmation modal."""
        if self._closed:
            return False
        req_id = uuid.uuid4().hex[:12]
        ev = threading.Event()
        with self._lock:
            self._pending_confirmations[req_id] = {
                "event": ev,
                "approved": False,
                "prompt": str(prompt),
            }
        action_summary, target_res, why_text = self._parse_prompt_details(str(prompt))
        self._emit(
            "tool_confirmation_requested",
            {
                "request_id": req_id,
                "prompt": str(prompt),
                "proposed_action": action_summary,
                "target_resource": target_res,
                "why_required": why_text,
            },
        )
        completed = ev.wait(timeout=125.0)
        with self._lock:
            entry = self._pending_confirmations.pop(req_id, None)
        return bool(completed and entry and entry.get("approved"))

    @staticmethod
    def _parse_prompt_details(prompt_text: str) -> tuple[str, str, str]:
        lower = prompt_text.lower()
        if "delete" in lower:
            action = "Delete Local File"
            why = "File deletion permanently removes data on disk and cannot be undone."
        elif "overwrite" in lower or "write" in lower:
            action = "Modify / Overwrite File"
            why = "Overwriting replaces existing file contents and requires single-use consent."
        elif "launch" in lower or "open" in lower:
            action = "Open Local Application"
            why = "Launching external desktop processes requires explicit permission."
        else:
            action = "Protected System Action"
            why = "Approving issues a single-use cryptographic token bound to this exact resource."
        target = "See details below"
        m = re.search(r"['\"]([^'\"]+)['\"]", prompt_text)
        if m:
            target = m.group(1)
        return action, target, why

    def _open_native_file_dialog(self, title: str, filetypes: List[tuple[str, str]], save: bool = False) -> Optional[str]:
        win = self._window
        if win is not None:
            try:
                import webview
                dlg_type = webview.FileDialog.SAVE if save else webview.FileDialog.OPEN
                ft_strings = tuple(f"{desc} ({exts})" for desc, exts in filetypes)
                res = win.create_file_dialog(dlg_type, allow_multiple=False, file_types=ft_strings)
                if res:
                    return str(res[0] if isinstance(res, (list, tuple)) else res)
                return None
            except Exception as exc:
                logger.debug("PyWebView dialog unavailable (%s), trying tkinter fallback.", exc)
        try:
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            if save:
                chosen = filedialog.asksaveasfilename(parent=root, title=title, filetypes=filetypes)
            else:
                chosen = filedialog.askopenfilename(parent=root, title=title, filetypes=filetypes)
            root.destroy()
            return str(chosen) if chosen else None
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Public Restricted Bridge Methods
    # ------------------------------------------------------------------
    def ping(self) -> Dict[str, Any]:
        self._trigger_async_status_refresh()
        return {"ok": True, "status": self._collect_header_status(live_probe=False)}

    # ---------- Chat ----------
    def get_conversations(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "messages": self._orchestrator.memory_mgr.get_conversation_context(),
            "saved_sessions": self._orchestrator.memory_mgr.list_saved_sessions(),
            "attached_doc": self._get_attached_doc_summary(),
            "header_status": self._collect_header_status(live_probe=False),
        }

    def send_message(self, query: str, attachment_path: str = "") -> Dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            return {"ok": False, "error": "Message cannot be empty."}
        if attachment_path and not isinstance(attachment_path, str):
            return {"ok": False, "error": "Invalid attachment path."}

        with self._lock:
            if self._is_streaming:
                return {"ok": False, "error": "Assistant is already generating a response."}
            self._is_streaming = True
            self._stream_stop_event.clear()

        clean_q = query.strip()
        attached = attachment_path.strip() if attachment_path else (self._attached_doc_path or "")
        if self._attached_doc_path:
            self._attached_doc_path = None
            self._emit("attachment_changed", {"attached_doc": None})

        request_id = uuid.uuid4().hex[:10]

        def _worker() -> None:
            collected: List[str] = []
            stopped = False
            err_msg: Optional[str] = None
            try:
                if attached and Path(attached).is_file():
                    try:
                        self._orchestrator.vector_store.add_document(Path(attached))
                    except Exception as exc:
                        warn_txt = f"\n[Attachment ingestion warning: {exc}]\n"
                        collected.append(warn_txt)
                        self._emit("chat_chunk", {"request_id": request_id, "chunk": warn_txt})

                for chunk in self._orchestrator.process_query_stream(
                    query=clean_q,
                    permit_web=bool(self._settings["web_search_enabled"]),
                    attached_doc_path=attached or None,
                    confirmation_callback=self._request_tool_approval_threadsafe,
                ):
                    if self._stream_stop_event.is_set() or self._closed:
                        stopped = True
                        stop_note = "\n[Generation stopped by user.]"
                        collected.append(stop_note)
                        self._emit("chat_chunk", {"request_id": request_id, "chunk": stop_note})
                        break
                    collected.append(chunk)
                    self._emit("chat_chunk", {"request_id": request_id, "chunk": chunk})
            except Exception as exc:
                err_msg = str(exc)
                logger.exception("Chat worker failed")
                self._emit("chat_chunk", {"request_id": request_id, "chunk": f"\n[Error: {err_msg}]"})
            finally:
                with self._lock:
                    self._is_streaming = False
                self._emit(
                    "chat_complete",
                    {
                        "request_id": request_id,
                        "full_text": "".join(collected).strip(),
                        "stopped": stopped,
                        "error": err_msg,
                    },
                )
                self._emit("status_update", self._collect_header_status())

        threading.Thread(target=_worker, daemon=True, name="NebulaChatWorker").start()
        return {"ok": True, "request_id": request_id, "attached_doc": Path(attached).name if attached else None}

    def stop_generation(self) -> Dict[str, Any]:
        self._stream_stop_event.set()
        return {"ok": True, "stopping": True}

    def new_chat(self) -> Dict[str, Any]:
        if self._is_streaming:
            self._stream_stop_event.set()
        self._orchestrator.memory_mgr.clear_short_term()
        self._attached_doc_path = None
        self._emit("attachment_changed", {"attached_doc": None})
        return {"ok": True}

    def pick_chat_attachment(self) -> Dict[str, Any]:
        chosen = self._open_native_file_dialog(
            "Attach Document for Offline RAG",
            [("Supported Documents", "*.pdf;*.txt;*.md;*.docx;*.py;*.json;*.csv"), ("All Files", "*.*")],
        )
        if not chosen:
            return {"ok": False, "cancelled": True}
        p = Path(chosen)
        if not p.is_file():
            return {"ok": False, "error": "Selected file does not exist."}
        if p.suffix.lower() not in ALLOWED_DOC_EXTENSIONS:
            return {"ok": False, "error": f"Unsupported file format '{p.suffix}'. Supported: {', '.join(sorted(ALLOWED_DOC_EXTENSIONS))}"}
        self._attached_doc_path = str(p.resolve())
        summary = {"name": p.name, "path": self._attached_doc_path}
        self._emit("attachment_changed", {"attached_doc": summary})
        return {"ok": True, "attached_doc": summary}

    def clear_attachment(self) -> Dict[str, Any]:
        self._attached_doc_path = None
        self._emit("attachment_changed", {"attached_doc": None})
        return {"ok": True}

    # ---------- Memory ----------
    def _serialize_memories(self, search: str = "") -> Dict[str, Any]:
        needle = (search or "").strip().lower()
        facts = self._orchestrator.memory_mgr.get_all_facts()
        updated_str = ""
        try:
            pfile = self._orchestrator.memory_mgr.profile_file
            if pfile.exists():
                updated_str = datetime.fromtimestamp(pfile.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass

        items: List[Dict[str, str]] = []
        for k, v in facts.items():
            val_str = str(v)
            if needle and needle not in str(k).lower() and needle not in val_str.lower():
                continue
            imp, _sk, _sv = MemoryManager.classify_statement(val_str)
            k_low = str(k).lower()
            if imp.value in ("important", "long_term") or any(w in k_low for w in ("name", "college", "role", "location", "user")):
                category = "Profile / Identity"
            elif imp.value == "useful" or "favorite" in k_low or "prefer" in k_low:
                category = "Preference"
            else:
                category = "Saved Fact"
            items.append(
                {
                    "key": str(k),
                    "value": val_str,
                    "category": category,
                    "updated_at": updated_str or "Local Session",
                }
            )
        return {
            "ok": True,
            "items": items,
            "total": len(facts),
            "sessions": self._orchestrator.memory_mgr.list_saved_sessions(),
            "memory_enabled": bool(self._orchestrator.memory_mgr.is_enabled),
        }

    def get_memories(self, search: str = "") -> Dict[str, Any]:
        if not isinstance(search, str):
            return {"ok": False, "error": "Search query must be text."}
        return self._serialize_memories(search)

    def create_memory(self, key: str, value: str) -> Dict[str, Any]:
        if not isinstance(key, str) or not key.strip():
            return {"ok": False, "error": "Memory key is required."}
        if not isinstance(value, str) or not value.strip():
            return {"ok": False, "error": "Memory value cannot be empty."}
        clean_k = key.strip()
        clean_v = value.strip()
        if not self._orchestrator.memory_mgr.is_enabled:
            return {"ok": False, "error": "Local memory persistence is currently paused in Settings."}
        ok = self._orchestrator.memory_mgr.remember_fact(clean_k, clean_v)
        if not ok:
            return {"ok": False, "error": f"Failed to persist memory '{clean_k}'."}
        res = self._serialize_memories()
        res["message"] = f"Saved memory '{clean_k}'."
        self._emit("status_update", self._collect_header_status())
        return res

    def update_memory(self, key: str, value: str) -> Dict[str, Any]:
        if not isinstance(key, str) or not key.strip():
            return {"ok": False, "error": "Memory key is required."}
        if not isinstance(value, str) or not value.strip():
            return {"ok": False, "error": "Updated value cannot be empty."}
        clean_k = key.strip()
        if clean_k not in self._orchestrator.memory_mgr.get_all_facts():
            return {"ok": False, "error": f"Memory '{clean_k}' does not exist."}
        ok = self._orchestrator.memory_mgr.remember_fact(clean_k, value.strip())
        if not ok:
            return {"ok": False, "error": f"Failed to update memory '{clean_k}'."}
        res = self._serialize_memories()
        res["message"] = f"Updated memory '{clean_k}'."
        return res

    def delete_memory(self, key: str) -> Dict[str, Any]:
        if not isinstance(key, str) or not key.strip():
            return {"ok": False, "error": "Memory key is required."}
        clean_k = key.strip()
        removed = self._orchestrator.memory_mgr.forget_fact(clean_k)
        if not removed:
            return {"ok": False, "error": f"Memory '{clean_k}' was not found."}
        res = self._serialize_memories()
        res["message"] = f"Removed memory '{clean_k}'."
        self._emit("status_update", self._collect_header_status())
        return res

    def save_session(self, title: str) -> Dict[str, Any]:
        if not isinstance(title, str) or not title.strip():
            return {"ok": False, "error": "Session title is required."}
        sid = self._orchestrator.memory_mgr.save_session(title.strip())
        res = self._serialize_memories()
        res["session_id"] = sid
        res["message"] = f"Session saved ({sid})."
        return res

    def export_memory(self, file_path: str = "") -> Dict[str, Any]:
        target = file_path.strip() if isinstance(file_path, str) and file_path.strip() else self._open_native_file_dialog(
            "Export Memory JSON", [("JSON Files", "*.json")], save=True
        )
        if not target:
            return {"ok": False, "cancelled": True}
        out_path = Path(target)
        if out_path.suffix.lower() != ".json":
            out_path = out_path.with_suffix(".json")
        self._orchestrator.memory_mgr.export_memory(out_path)
        return {"ok": True, "path": str(out_path), "message": f"Exported memory to {out_path.name}."}

    def import_memory(self, file_path: str = "") -> Dict[str, Any]:
        target = file_path.strip() if isinstance(file_path, str) and file_path.strip() else self._open_native_file_dialog(
            "Import Memory JSON", [("JSON Files", "*.json")]
        )
        if not target:
            return {"ok": False, "cancelled": True}
        in_path = Path(target)
        if not in_path.is_file():
            return {"ok": False, "error": "Selected JSON file does not exist."}
        try:
            self._orchestrator.memory_mgr.import_memory(in_path)
        except Exception as exc:
            return {"ok": False, "error": f"Import failed: {exc}"}
        res = self._serialize_memories()
        res["message"] = f"Imported memory from {in_path.name}."
        self._emit("status_update", self._collect_header_status())
        return res

    def clear_memory(self) -> Dict[str, Any]:
        self._orchestrator.memory_mgr.clear_all_memory()
        res = self._serialize_memories()
        res["message"] = "Cleared all long-term memories and saved sessions."
        self._emit("status_update", self._collect_header_status())
        return res

    # ---------- Documents (RAG) ----------
    def list_documents(self) -> Dict[str, Any]:
        docs = self._orchestrator.vector_store.list_documents()
        total_chunks = sum(int(d.get("chunk_count", 0) or 0) for d in docs)
        return {
            "ok": True,
            "documents": docs,
            "count": len(docs),
            "total_chunks": total_chunks,
            "supported_extensions": sorted(ALLOWED_DOC_EXTENSIONS),
        }

    def _ingest_path_async(self, path_obj: Path) -> Dict[str, Any]:
        if not path_obj.is_file():
            return {"ok": False, "error": f"File not found: {path_obj}"}
        if path_obj.suffix.lower() not in ALLOWED_DOC_EXTENSIONS:
            return {
                "ok": False,
                "error": f"Unsupported file format '{path_obj.suffix}'. Supported: {', '.join(sorted(ALLOWED_DOC_EXTENSIONS))}",
            }

        self._emit("document_progress", {"filename": path_obj.name, "status": "indexing"})

        def _worker() -> None:
            try:
                doc_id = self._orchestrator.vector_store.add_document(path_obj)
                docs = self._orchestrator.vector_store.list_documents()
                match = next((d for d in docs if d["doc_id"] == doc_id), None)
                chunks_n = match.get("chunk_count", 0) if match else 0
                self._emit(
                    "document_indexed",
                    {
                        "ok": True,
                        "doc_id": doc_id,
                        "filename": path_obj.name,
                        "chunk_count": chunks_n,
                        "documents": docs,
                    },
                )
            except Exception as exc:
                self._emit(
                    "document_error",
                    {
                        "ok": False,
                        "filename": path_obj.name,
                        "error": str(exc),
                    },
                )
            finally:
                self._emit("status_update", self._collect_header_status())

        threading.Thread(target=_worker, daemon=True, name="NebulaDocIngest").start()
        return {"ok": True, "queued": True, "filename": path_obj.name}

    def upload_document(self, file_path: str) -> Dict[str, Any]:
        if not isinstance(file_path, str) or not file_path.strip():
            return {"ok": False, "error": "Document path cannot be empty."}
        return self._ingest_path_async(Path(file_path.strip()))

    def upload_document_content(self, filename: str, content_b64: str) -> Dict[str, Any]:
        """Accepts drag-and-dropped file bytes from WebView and ingests safely."""
        if not isinstance(filename, str) or not filename.strip():
            return {"ok": False, "error": "Filename is required."}
        if not isinstance(content_b64, str) or not content_b64:
            return {"ok": False, "error": "File payload is empty."}

        safe_name = Path(filename.strip()).name
        safe_name = re.sub(r"[^A-Za-z0-9._\- ]+", "_", safe_name).strip()
        ext = Path(safe_name).suffix.lower()
        if not safe_name or ext not in ALLOWED_DOC_EXTENSIONS:
            return {
                "ok": False,
                "error": f"Unsupported file format '{ext}'. Supported: {', '.join(sorted(ALLOWED_DOC_EXTENSIONS))}",
            }

        try:
            raw_payload = content_b64.split(",", 1)[-1]
            raw_bytes = base64.b64decode(raw_payload, validate=True)
        except Exception:
            return {"ok": False, "error": "Invalid base64 file encoding."}

        if not raw_bytes:
            return {"ok": False, "error": f"Uploaded file '{safe_name}' is empty."}
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            return {"ok": False, "error": "File exceeds the 25 MB upload limit."}

        dest = (self._uploads_dir / safe_name).resolve()
        if not dest.is_relative_to(self._uploads_dir.resolve()):
            return {"ok": False, "error": "Invalid upload destination."}
        dest.write_bytes(raw_bytes)
        return self._ingest_path_async(dest)

    def pick_and_upload_document(self) -> Dict[str, Any]:
        chosen = self._open_native_file_dialog(
            "Select Document for Offline RAG",
            [("Supported Documents", "*.pdf;*.txt;*.md;*.docx;*.py;*.json;*.csv"), ("All Files", "*.*")],
        )
        if not chosen:
            return {"ok": False, "cancelled": True}
        return self._ingest_path_async(Path(chosen))

    def query_document(self, query: str, top_k: int = 4) -> Dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            return {"ok": False, "error": "Enter a search query first."}
        k = max(1, min(10, int(top_k or 4)))
        try:
            hits = self._orchestrator.vector_store.search_ranked(query.strip(), top_k=k, min_score=0.1)
            return {
                "ok": True,
                "hits": [
                    {
                        "doc_id": r.doc_id,
                        "doc_name": r.doc_name,
                        "chunk_index": r.chunk_index,
                        "score": round(float(r.score), 3),
                        "text": r.text.strip(),
                    }
                    for r in hits
                ],
            }
        except Exception as exc:
            return {"ok": False, "error": f"Retrieval failed: {exc}"}

    def delete_document(self, doc_id: str) -> Dict[str, Any]:
        if not isinstance(doc_id, str) or not doc_id.strip():
            return {"ok": False, "error": "Document ID is required."}
        deleted = self._orchestrator.vector_store.delete_document(doc_id.strip())
        if not deleted:
            return {"ok": False, "error": "Document not found."}
        res = self.list_documents()
        res["message"] = "Document removed from vector index."
        self._emit("status_update", self._collect_header_status())
        return res

    def set_attached_document(self, doc_id: str) -> Dict[str, Any]:
        if not isinstance(doc_id, str) or not doc_id.strip():
            return {"ok": False, "error": "Document ID is required."}
        doc = next((d for d in self._orchestrator.vector_store.list_documents() if d["doc_id"] == doc_id.strip()), None)
        if not doc:
            return {"ok": False, "error": "Selected document not found."}
        doc_path = doc.get("path", "")
        if not doc_path or not Path(doc_path).is_file():
            return {"ok": False, "error": f"Source file for '{doc['name']}' is no longer on disk."}
        self._attached_doc_path = doc_path
        summary = {"name": doc["name"], "path": doc_path}
        self._emit("attachment_changed", {"attached_doc": summary})
        return {"ok": True, "attached_doc": summary}

    # ---------- Tools & Security ----------
    def list_tools(self) -> Dict[str, Any]:
        catalog = self._orchestrator.tool_mgr.list_tools()
        hints = {
            "calculator": "Expression (example: (25 + 15) * 3)",
            "system_info": "No arguments required",
            "time_tool": "No arguments required",
            "app_launcher": "Whitelisted app name (notepad, calc, chrome, edge, explorer)",
            "read_file": "Full local file path to inspect",
            "write_file": "Target file path and file content",
            "delete_file": "Target local file path to delete (requires approval)",
        }
        for item in catalog:
            name = item["name"]
            item["requires_approval"] = bool(item["is_dangerous"] or name == "write_file")
            item["arg_hint"] = hints.get(name, "Arguments")
            item["last_result"] = self._tool_last_results.get(name)
        return {"ok": True, "tools": catalog, "strict_tokens": bool(getattr(self._orchestrator.tool_mgr, "strict_tokens", True))}

    def pick_tool_file(self) -> Dict[str, Any]:
        chosen = self._open_native_file_dialog("Select File Path", [("All Files", "*.*")])
        if not chosen:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "path": str(chosen)}

    def execute_tool(self, tool_name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not isinstance(tool_name, str) or not tool_name.strip():
            return {"ok": False, "error": "Tool name is required."}
        if args is not None and not isinstance(args, dict):
            return {"ok": False, "error": "Tool arguments must be a dictionary."}

        clean_name = tool_name.strip()
        registered = {t["name"] for t in self._orchestrator.tool_mgr.list_tools()}
        if clean_name not in registered:
            return {"ok": False, "error": f"Unknown tool '{clean_name}'."}

        safe_args = dict(args or {})
        # Always start unconfirmed (user_confirmed=False) and issue single-use server-side tokens.
        res = self._orchestrator.tool_mgr.execute(clean_name, safe_args, user_confirmed=False)
        if res.requires_confirmation and res.approval_token:
            token = res.approval_token
            action_sum, target_res, why_txt = self._parse_prompt_details(res.confirmation_prompt or clean_name)
            with self._lock:
                self._staged_tool_tokens[token] = {
                    "tool_name": clean_name,
                    "args": safe_args,
                    "prompt": res.confirmation_prompt or "",
                }
            self._tool_last_results[clean_name] = {"success": None, "summary": "Awaiting user approval"}
            return {
                "ok": True,
                "requires_confirmation": True,
                "approval_token": token,
                "tool_name": clean_name,
                "prompt": res.confirmation_prompt,
                "proposed_action": action_sum,
                "target_resource": target_res,
                "why_required": why_txt,
                "audit": self.get_tool_audit().get("events", []),
            }

        summary = str(res.output) if res.success else str(res.error or "Execution failed")
        self._tool_last_results[clean_name] = {"success": bool(res.success), "summary": summary[:80]}
        return {
            "ok": True,
            "requires_confirmation": False,
            "success": bool(res.success),
            "tool_name": clean_name,
            "output": res.output,
            "error": res.error,
            "audit": self.get_tool_audit().get("events", []),
        }

    def approve_tool(self, approval_token: str) -> Dict[str, Any]:
        if not isinstance(approval_token, str) or not approval_token.strip():
            return {"ok": False, "error": "Valid approval_token is required."}
        token = approval_token.strip()
        with self._lock:
            staged = self._staged_tool_tokens.pop(token, None)
        if not staged:
            return {"ok": False, "error": "Approval token is unknown, expired, or already used."}

        tname = staged["tool_name"]
        res = self._orchestrator.tool_mgr.execute(tname, staged["args"], approval_token=token)
        summary = str(res.output) if res.success else str(res.error or "Approved execution failed")
        self._tool_last_results[tname] = {"success": bool(res.success), "summary": summary[:80]}
        return {
            "ok": True,
            "success": bool(res.success),
            "tool_name": tname,
            "output": res.output,
            "error": res.error,
            "audit": self.get_tool_audit().get("events", []),
        }

    def reject_tool(self, approval_token: str, reason: str = "User rejected in Nebula Tools") -> Dict[str, Any]:
        if not isinstance(approval_token, str) or not approval_token.strip():
            return {"ok": False, "error": "Valid approval_token is required."}
        token = approval_token.strip()
        with self._lock:
            staged = self._staged_tool_tokens.pop(token, None)
        if not staged:
            return {"ok": False, "error": "Approval token is unknown or already resolved."}
        tname = staged["tool_name"]
        clean_reason = str(reason or "User rejected").strip()
        self._orchestrator.tool_mgr.reject_approval(token, reason=clean_reason)
        self._tool_last_results[tname] = {"success": False, "summary": f"Rejected: {clean_reason[:60]}"}
        return {
            "ok": True,
            "success": False,
            "tool_name": tname,
            "error": f"Operation rejected by user ({clean_reason}).",
            "audit": self.get_tool_audit().get("events", []),
        }

    def resolve_confirmation(self, request_id: str, approved: bool) -> Dict[str, Any]:
        """Resolves a pending modal confirmation triggered by Chat or Planner execution."""
        if not isinstance(request_id, str) or not request_id.strip():
            return {"ok": False, "error": "Invalid confirmation request ID."}
        with self._lock:
            entry = self._pending_confirmations.get(request_id.strip())
            if not entry:
                return {"ok": False, "error": "Confirmation request expired or not found."}
            entry["approved"] = bool(approved)
            entry["event"].set()
        return {"ok": True, "approved": bool(approved)}

    def get_tool_audit(self, limit: int = 25) -> Dict[str, Any]:
        audit_path = self._orchestrator.tool_mgr.audit_log_path
        events: List[Dict[str, Any]] = []
        if audit_path.exists():
            try:
                raw_lines = audit_path.read_text(encoding="utf-8", errors="replace").splitlines()
                for line in raw_lines[-max(1, min(100, int(limit or 25))):]:
                    try:
                        events.append(json.loads(line))
                    except Exception:
                        pass
            except Exception as exc:
                return {"ok": False, "error": str(exc), "events": []}
        events.reverse()
        return {"ok": True, "events": events}

    # ---------- Planner ----------
    @staticmethod
    def _serialize_plan(plan: Optional[TaskPlan]) -> Optional[Dict[str, Any]]:
        if plan is None:
            return None
        return {
            "goal": plan.goal,
            "category": plan.category.value,
            "is_executable": bool(getattr(plan, "is_executable", True)),
            "is_complete": plan.is_complete(),
            "has_failed": plan.has_failed(),
            "steps": [
                {
                    "step_id": s.step_id,
                    "title": s.title,
                    "description": s.description,
                    "action_type": s.action_type,
                    "tool_name": s.tool_name or ("Self-Study" if s.action_type == "study" else "LLM/Local"),
                    "state": s.state.value,
                    "result": str(s.result) if s.result is not None else None,
                    "error": s.error,
                }
                for s in plan.steps
            ],
        }

    def get_plan(self) -> Dict[str, Any]:
        return {"ok": True, "plan": self._serialize_plan(self._current_plan), "busy": self._planner_busy}

    def generate_plan(self, goal: str) -> Dict[str, Any]:
        if not isinstance(goal, str):
            return {"ok": False, "error": "Goal must be a string."}
        clean_goal = goal.strip()
        err = TaskPlanner.validate_goal(clean_goal)
        if err:
            return {"ok": False, "error": err}
        with self._lock:
            if self._planner_busy:
                return {"ok": False, "error": "Planner is currently busy."}
            self._planner_busy = True

        self._emit("planner_busy", {"busy": True, "mode": "generating", "goal": clean_goal})

        def _worker() -> None:
            plan_obj: Optional[TaskPlan] = None
            err_msg: Optional[str] = None
            try:
                llm_prov = getattr(self._llm.model_mgr, "active_provider", None)
                plan_obj = TaskPlanner.create_plan_for_goal(clean_goal, llm_provider=llm_prov)
                self._current_plan = plan_obj
            except Exception as exc:
                err_msg = str(exc)
            finally:
                with self._lock:
                    self._planner_busy = False
                self._emit(
                    "planner_updated",
                    {
                        "ok": err_msg is None and plan_obj is not None,
                        "error": err_msg,
                        "plan": self._serialize_plan(plan_obj),
                        "busy": False,
                    },
                )

        threading.Thread(target=_worker, daemon=True, name="NebulaPlanGen").start()
        return {"ok": True, "queued": True, "goal": clean_goal}

    def execute_plan(self, goal: str = "") -> Dict[str, Any]:
        clean_goal = (goal or "").strip()
        if self._current_plan is not None and (not clean_goal or self._current_plan.goal == clean_goal):
            target_goal = self._current_plan.goal
        else:
            err = TaskPlanner.validate_goal(clean_goal)
            if err:
                return {"ok": False, "error": err}
            target_goal = clean_goal

        with self._lock:
            if self._planner_busy:
                return {"ok": False, "error": "Planner is currently busy."}
            self._planner_busy = True

        self._emit("planner_busy", {"busy": True, "mode": "executing", "goal": target_goal})

        def _worker() -> None:
            try:
                plan = self._current_plan
                if plan is None or plan.goal != target_goal:
                    llm_prov = getattr(self._llm.model_mgr, "active_provider", None)
                    plan = TaskPlanner.create_plan_for_goal(target_goal, llm_provider=llm_prov)
                    self._current_plan = plan
                    self._emit("planner_updated", {"ok": True, "plan": self._serialize_plan(plan), "busy": True})

                if not getattr(plan, "is_executable", True):
                    notice = (
                        "Advisory / Study Schedule: Automated computer-tool execution is disabled for "
                        "learning plans so study steps are not falsely marked completed."
                    )
                    self._emit("planner_log", {"chunk": notice})
                    self._emit(
                        "planner_updated",
                        {
                            "ok": True,
                            "advisory_only": True,
                            "notice": notice,
                            "plan": self._serialize_plan(plan),
                            "busy": False,
                        },
                    )
                    return

                step_cb = lambda _step, prompt: self._request_tool_approval_threadsafe(prompt)
                for update in self._orchestrator.agent_executor.execute_plan_stream(
                    plan,
                    custom_action_handler=lambda step: self._orchestrator._execute_plan_step(step, goal=target_goal),
                    confirmation_callback=step_cb,
                ):
                    if self._closed:
                        break
                    self._emit("planner_log", {"chunk": update})
                    self._emit("planner_updated", {"ok": True, "plan": self._serialize_plan(plan), "busy": True})
            except Exception as exc:
                self._emit("planner_log", {"chunk": f"\n[Execution Error]: {exc}\n"})
            finally:
                with self._lock:
                    self._planner_busy = False
                self._emit(
                    "planner_updated",
                    {"ok": True, "plan": self._serialize_plan(self._current_plan), "busy": False},
                )

        threading.Thread(target=_worker, daemon=True, name="NebulaPlanExec").start()
        return {"ok": True, "queued": True, "goal": target_goal}

    # ---------- System Status, KB & Telemetry ----------
    def get_system_status(self) -> Dict[str, Any]:
        sys_res = SystemInfoTool().execute()
        time_res = TimeTool().execute()
        llm_status = self._llm.model_mgr.get_status()
        net_online = bool(self._monitor.is_online())
        sim_off = bool(self._monitor.is_simulated_offline())
        docs = self._orchestrator.vector_store.list_documents()
        chunk_total = sum(int(d.get("chunk_count", 0) or 0) for d in docs)
        mem_count = len(self._orchestrator.memory_mgr.get_all_facts())
        sess_count = len(self._orchestrator.memory_mgr.list_saved_sessions())

        return {
            "ok": True,
            "telemetry": sys_res.output if sys_res.success else {},
            "time": time_res.output if time_res.success else {},
            "ollama": {
                "provider": llm_status.get("provider"),
                "configured_model": llm_status.get("configured_model"),
                "available": bool(llm_status.get("is_available")),
                "installed_models": llm_status.get("installed_models") or [],
            },
            "network": {
                "online": net_online,
                "simulated_offline": sim_off,
                "web_search_enabled": bool(self._settings["web_search_enabled"]),
            },
            "knowledge": {
                "verified_facts": self._ke.count_facts(),
                "pending_conflicts": len(self._ke.get_review_queue("PENDING")),
                "indexed_docs": len(docs),
                "total_chunks": chunk_total,
                "long_term_memories": mem_count,
                "saved_sessions": sess_count,
                "memory_enabled": bool(self._orchestrator.memory_mgr.is_enabled),
                "strict_tokens": bool(getattr(self._orchestrator.tool_mgr, "strict_tokens", True)),
            },
        }

    def sync_sources(self) -> Dict[str, Any]:
        if not self._monitor.is_online():
            return {"ok": False, "error": "Cannot synchronize while network is offline."}
        results = self._sync_engine.sync_all()
        if not results:
            return {"ok": False, "error": "No trusted sources configured."}
        failed = [r for r in results if r.status == "FAILED"]
        total_up = sum(r.facts_updated for r in results)
        total_add = sum(r.facts_added for r in results)
        self._emit("status_update", self._collect_header_status())
        return {
            "ok": len(failed) == 0,
            "updated": total_up,
            "added": total_add,
            "failed": len(failed),
            "message": f"Sync complete: Updated {total_up}, Added {total_add}, Failed {len(failed)}.",
        }

    def get_fact_history(self) -> Dict[str, Any]:
        rows = self._ke.get_history()
        return {
            "ok": True,
            "history": [
                {
                    "timestamp": r.timestamp,
                    "version": r.version,
                    "entity": r.entity,
                    "attribute": r.attribute,
                    "old_value": r.old_value or "(Initial)",
                    "new_value": r.new_value,
                    "source": r.source,
                }
                for r in rows
            ],
        }

    def get_review_queue(self) -> Dict[str, Any]:
        items = self._ke.get_review_queue(status="PENDING")
        return {
            "ok": True,
            "items": [
                {
                    "id": it.id,
                    "entity": it.entity,
                    "attribute": it.attribute,
                    "current_value": it.current_value,
                    "incoming_value": it.incoming_value,
                    "reason": it.conflict_reason,
                }
                for it in items
            ],
        }

    def resolve_review(self, item_id: int, accept: bool) -> Dict[str, Any]:
        try:
            iid = int(item_id)
        except Exception:
            return {"ok": False, "error": "Invalid conflict ID."}
        ok = self._ke.resolve_review(iid, accept_incoming=bool(accept), notes="Resolved from Nebula GUI")
        if not ok:
            return {"ok": False, "error": f"Conflict #{iid} not found."}
        self._emit("status_update", self._collect_header_status())
        res = self.get_review_queue()
        res["message"] = f"Conflict #{iid} {'accepted' if accept else 'rejected'}."
        return res

    def add_fact(self, entity: str, attribute: str, value: str, source: str = "User Manual Entry", category: str = "general") -> Dict[str, Any]:
        if not all(isinstance(x, str) and x.strip() for x in (entity, attribute, value)):
            return {"ok": False, "error": "Entity, Attribute, and Value are required."}
        incoming = Fact(
            entity=entity.strip(),
            attribute=attribute.strip(),
            value=value.strip(),
            source=(source or "User Manual Entry").strip(),
            source_priority=80,
            category=(category or "general").strip(),
            confidence=1.0,
        )
        action, reason = self._ke.apply_incoming_fact(incoming)
        self._emit("status_update", self._collect_header_status())
        return {"ok": True, "action": action.value, "reason": reason, "message": f"Saved fact: {entity.strip()} {attribute.strip()} = {value.strip()}"}

    # ---------- Settings & Models ----------
    def get_settings(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "settings": dict(self._settings),
            "backups": [b.name for b in self._bm.list_backups()],
            "models": self.list_models().get("models", []),
        }

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(patch, dict):
            return {"ok": False, "error": "Settings update must be an object."}

        changed = False
        if "web_search_enabled" in patch:
            if not isinstance(patch["web_search_enabled"], bool):
                return {"ok": False, "error": "web_search_enabled must be boolean."}
            self._settings["web_search_enabled"] = patch["web_search_enabled"]
            changed = True

        if "simulated_offline" in patch:
            if not isinstance(patch["simulated_offline"], bool):
                return {"ok": False, "error": "simulated_offline must be boolean."}
            self._settings["simulated_offline"] = patch["simulated_offline"]
            changed = True

        if "memory_enabled" in patch:
            if not isinstance(patch["memory_enabled"], bool):
                return {"ok": False, "error": "memory_enabled must be boolean."}
            self._settings["memory_enabled"] = patch["memory_enabled"]
            changed = True

        if changed:
            self._apply_settings_to_backend()
            self._save_persisted_settings()
            self._emit("status_update", self._collect_header_status())

        return {"ok": True, "settings": dict(self._settings), "header_status": self._collect_header_status()}

    def list_models(self) -> Dict[str, Any]:
        models: List[str] = []
        avail = False
        try:
            avail = bool(self._llm.model_mgr.active_provider.is_available())
            if avail:
                models = list(self._llm.model_mgr.active_provider.list_models())
        except Exception:
            models = []
        active = self._llm.model_mgr.active_model
        if active and active not in models:
            models = [active] + models
        return {"ok": True, "available": avail, "active_model": active, "models": models}

    def switch_model(self, model_name: str) -> Dict[str, Any]:
        if not isinstance(model_name, str) or not model_name.strip():
            return {"ok": False, "error": "Model name cannot be empty."}
        chosen = model_name.strip()
        ok, msg = self._llm.model_mgr.validate_and_switch_model(chosen)
        if not ok:
            return {"ok": False, "error": msg}
        self._llm.model = chosen
        self._settings["selected_model"] = chosen
        self._save_persisted_settings()
        self._emit("status_update", self._collect_header_status())
        return {"ok": True, "active_model": chosen, "message": msg}

    def create_backup(self) -> Dict[str, Any]:
        try:
            snap = self._bm.create_backup(tag="manual_nebula")
            return {
                "ok": True,
                "filename": snap.name,
                "backups": [b.name for b in self._bm.list_backups()],
                "message": f"Backup created: {snap.name}",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Backup failed: {exc}"}

    # ---------- About ----------
    def get_about_info(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "name": "OfflineMind Nebula",
            "version": "1.0.0",
            "architecture": "Local-First Python Engine + PyWebView Nebula Glass UI",
            "team": "OfflineMind 5-Member Engineering Team (College Mini-Project)",
            "features": [
                "Local AI Chat (Ollama streaming + extractive offline fallback)",
                "Long-Term Persistent Memory (profile facts, preferences & saved sessions)",
                "Local Document RAG (SQLite blake2b vectors with strict provenance)",
                "Sandboxed Tools (calculator, system info, time, app launcher, file tools)",
                "Multi-Step Task Planner & Controlled Executor (learning vs executable isolation)",
                "Trusted Source Sync & Conflict Review Queue (history + version backups)",
                "Offline-First Network State Machine (simulated offline killswitch)",
                "Nebula PyWebView Desktop Workspace (with Tkinter fallback)",
                "Fail-Closed Security Controls (single-use tokens, path checks, JSONL audit)",
            ],
            "security_guarantees": [
                "Strict single-use approval tokens bound to exact tool name and arguments",
                "Fail-closed JSONL security audit logging for destructive actions",
                "Symlink escape rejection and sensitive system path blocking",
                "No unrestricted eval/exec or arbitrary shell endpoints exposed to UI",
                "Restrictive local Content Security Policy and external navigation blocking",
            ],
            "runtime": {
                "python": f"{platform.python_version()} ({sys.executable})",
                "platform": platform.platform(),
                "data_dir": str(self._data_dir),
                "database": str(self._db.db_path),
                "audit_log": str(self._orchestrator.tool_mgr.audit_log_path),
            },
        }
