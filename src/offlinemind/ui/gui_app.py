"""Modern Dark Glassmorphic Desktop GUI for OfflineMind using Tkinter."""

from __future__ import annotations
import json
import platform
import queue
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk
from typing import Any, Callable, Dict, Optional

from offlinemind.config import BACKUP_DIR, DATA_DIR, DB_PATH, ENABLE_BACKGROUND_HARVESTER, MOCK_SERVER_URL, SEED_DATA_PATH
from offlinemind.core.knowledge_engine import KnowledgeEngine
from offlinemind.core.orchestrator import AssistantOrchestrator
from offlinemind.core.planner import PlanStep, TaskPlan, TaskPlanner
from offlinemind.db.backup import BackupManager
from offlinemind.db.connection import DatabaseManager
from offlinemind.llm.llm_client import LLMService
from offlinemind.sync.sync_engine import SyncEngine
from offlinemind.tools.system_tools import SystemInfoTool, TimeTool
from offlinemind.ui import theme
from offlinemind.ui.dialogs import (
    AddFactModal,
    HistoryModal,
    ImportKnowledgeModal,
    ReviewQueueModal,
    ToolApprovalDialog,
)


class OfflineMindGUI(tk.Tk):
    """Main Desktop Application Window for OfflineMind."""

    NAV_ITEMS = [
        ("chat", "💬  Chat", "Conversational AI, RAG & Quick Actions"),
        ("memory", "🧠  Memory", "Long-Term Facts & Saved Sessions"),
        ("documents", "📄  Documents (RAG)", "Local Document Ingestion & Vector Search"),
        ("tools", "🛠️  Tools", "Sandboxed Tool Runner & Security Audit Log"),
        ("planner", "⚡  Planner", "Multi-Step Task Planning & Execution"),
        ("status", "📊  System Status", "Hardware, Local LLM, Network & Knowledge Stats"),
        ("settings", "⚙️  Settings", "Offline Controls, Model Switcher & Backups"),
        ("about", "ℹ️  About", "OfflineMind Architecture & Security Guarantees"),
    ]

    def __init__(self):
        super().__init__()
        self.title("OfflineMind — Personal Offline AI Assistant")
        self.geometry("1160x760")
        self.minsize(960, 640)
        self.configure(bg=theme.BG_APP)

        # Initialize Backend Components (reusing existing architecture)
        self.db = DatabaseManager(DB_PATH)
        self.bm = BackupManager(DB_PATH, BACKUP_DIR)
        self.ke = KnowledgeEngine(self.db)
        self.ke.seed_initial_data(SEED_DATA_PATH)
        self.llm = LLMService()

        # Single unified orchestrator + InternetManager (avoids duplicate connectivity monitor threads)
        self.orchestrator = AssistantOrchestrator(
            model_manager=self.llm.model_mgr,
            knowledge_engine=self.ke,
            web_search_enabled=True,
            enable_background_harvester=ENABLE_BACKGROUND_HARVESTER,
            confirmation_callback=self._request_tool_approval_threadsafe,
        )
        self.monitor = self.orchestrator.net_mgr
        self.sync_engine = SyncEngine(self.db, self.ke, self.bm, self.monitor)

        if not self.sync_engine.list_trusted_sources(active_only=False):
            self.sync_engine.add_trusted_source(
                name="Official University Registrar",
                url=f"{MOCK_SERVER_URL}/api/trusted_feed",
                priority=85,
            )

        self.web_enabled_var = tk.BooleanVar(value=True)
        self.sim_offline_var = tk.BooleanVar(value=False)
        self._stop_stream_event = threading.Event()
        self._poller_stop = threading.Event()
        self._attached_doc_path: Optional[str] = None
        self._last_assistant_reply: str = ""
        self._stream_start_index: Optional[str] = None
        self._stream_chunks: list[str] = []
        self._current_plan: Optional[TaskPlan] = None
        self._active_view_key: str = "chat"
        self._nav_buttons: Dict[str, tk.Button] = {}
        self._views: Dict[str, tk.Frame] = {}

        theme.configure_ttk_styles(self)
        self._build_layout()
        self.show_view("chat")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_status_poller()

        self._append_assistant_message(
            "**Welcome to OfflineMind**\n"
            "Your private AI assistant. Ask questions, explore documents, remember important information, and organize tasks."
        )

    # ------------------------------------------------------------------
    # Thread-Safe Approval & Shutdown Lifecycle
    # ------------------------------------------------------------------
    def _request_tool_approval_threadsafe(self, prompt: str) -> bool:
        """Marshals dangerous-tool approval prompts safely onto the Tkinter main thread."""
        if threading.current_thread() is threading.main_thread():
            dlg = ToolApprovalDialog(self, prompt)
            self.wait_window(dlg)
            return bool(dlg.approved)

        if self._poller_stop.is_set():
            return False

        decision_event = threading.Event()
        result_box = {"approved": False}

        def _open_on_main_thread() -> None:
            try:
                dlg = ToolApprovalDialog(self, prompt)
                self.wait_window(dlg)
                result_box["approved"] = bool(dlg.approved)
            except Exception:
                result_box["approved"] = False
            finally:
                decision_event.set()

        try:
            self.after(0, _open_on_main_thread)
        except Exception:
            return False

        completed = decision_event.wait(timeout=125.0)
        return bool(completed and result_box["approved"])

    def _safe_after(self, callback: Callable[[], None]) -> None:
        """Schedules a Tkinter main-thread callback safely even during shutdown."""
        if self._poller_stop.is_set():
            return
        try:
            self.after(0, callback)
        except (RuntimeError, tk.TclError):
            pass

    def _on_close(self) -> None:
        """Stops background threads and closes database handles cleanly."""
        self._poller_stop.set()
        self._stop_stream_event.set()
        try:
            self.orchestrator.net_mgr.stop()
        except Exception:
            pass
        if getattr(self.orchestrator, "harvester", None):
            try:
                self.orchestrator.harvester.stop()
            except Exception:
                pass
        try:
            self.db.close()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Main Shell: Sidebar + Top Header + Stacked View Container
    # ------------------------------------------------------------------
    def _build_layout(self) -> None:
        shell = tk.Frame(self, bg=theme.BG_APP)
        shell.pack(fill="both", expand=True)

        # 1. Left Sidebar
        sidebar = tk.Frame(
            shell,
            bg=theme.BG_SIDEBAR,
            width=230,
            highlightbackground=theme.BORDER_GLASS,
            highlightthickness=1,
        )
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand = tk.Frame(sidebar, bg=theme.BG_SIDEBAR, padx=16, pady=16)
        brand.pack(fill="x")
        tk.Label(brand, text="🧠  OfflineMind", bg=theme.BG_SIDEBAR, fg=theme.TEXT_PRIMARY, font=theme.FONT_TITLE, anchor="w").pack(
            fill="x"
        )
        tk.Label(brand, text="Personal Offline AI Agent", bg=theme.BG_SIDEBAR, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_SMALL, anchor="w").pack(
            fill="x", pady=(2, 0)
        )

        tk.Frame(sidebar, bg=theme.BORDER_GLASS, height=1).pack(fill="x", padx=12, pady=(0, 10))

        nav_top = tk.Frame(sidebar, bg=theme.BG_SIDEBAR, padx=10)
        nav_top.pack(fill="both", expand=True)

        for key, label, _subtitle in self.NAV_ITEMS:
            if key == "settings":
                tk.Frame(nav_top, bg=theme.BORDER_GLASS, height=1).pack(fill="x", padx=4, pady=10)
            btn = tk.Button(
                nav_top,
                text=label,
                command=lambda k=key: self.show_view(k),
                bg=theme.BG_SIDEBAR,
                fg=theme.TEXT_SECONDARY,
                activebackground=theme.BG_NAV_HOVER,
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                cursor="hand2",
                font=("Segoe UI", 10, "bold"),
                anchor="w",
                padx=14,
                pady=9,
            )
            btn.pack(fill="x", pady=2)
            self._nav_buttons[key] = btn

        # Sidebar bottom live status pill
        sidebar_footer = tk.Frame(sidebar, bg=theme.BG_SIDEBAR, padx=12, pady=12)
        sidebar_footer.pack(side="bottom", fill="x")
        self.sidebar_status_lbl = tk.Label(
            sidebar_footer,
            text="● Checking Mode...",
            bg=theme.BG_SURFACE,
            fg=theme.SUCCESS,
            font=theme.FONT_BADGE,
            padx=10,
            pady=6,
            highlightbackground=theme.BORDER_GLASS,
            highlightthickness=1,
        )
        self.sidebar_status_lbl.pack(fill="x")

        # 2. Right Workspace (Header + Views)
        right_pane = tk.Frame(shell, bg=theme.BG_APP)
        right_pane.pack(side="right", fill="both", expand=True)

        # Header Bar
        header = tk.Frame(
            right_pane,
            bg=theme.BG_HEADER,
            padx=18,
            pady=12,
            highlightbackground=theme.BORDER_GLASS,
            highlightthickness=1,
        )
        header.pack(fill="x")

        title_wrap = tk.Frame(header, bg=theme.BG_HEADER)
        title_wrap.pack(side="left")
        self.header_title_lbl = tk.Label(title_wrap, text="Chat", bg=theme.BG_HEADER, fg=theme.TEXT_PRIMARY, font=theme.FONT_H2, anchor="w")
        self.header_title_lbl.pack(anchor="w")
        self.header_sub_lbl = tk.Label(title_wrap, text="", bg=theme.BG_HEADER, fg=theme.TEXT_MUTED, font=theme.FONT_SMALL, anchor="w")
        self.header_sub_lbl.pack(anchor="w")

        pills = tk.Frame(header, bg=theme.BG_HEADER)
        pills.pack(side="right")

        self.docs_badge = tk.Label(
            pills, text="📄 0 Docs", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY, font=theme.FONT_BADGE, padx=10, pady=5
        )
        self.docs_badge.pack(side="left", padx=4)

        self.engine_badge = tk.Label(
            pills, text="⚡ LLM", bg=theme.BG_SURFACE_ALT, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_BADGE, padx=10, pady=5
        )
        self.engine_badge.pack(side="left", padx=4)

        self.web_badge = tk.Label(pills, text="🌐 Web: ON", bg=theme.ACCENT_BLUE, fg="#ffffff", font=theme.FONT_BADGE, padx=10, pady=5)
        self.web_badge.pack(side="left", padx=4)

        self.net_badge = tk.Label(pills, text="● CHECKING", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY, font=theme.FONT_BADGE, padx=10, pady=5)
        self.net_badge.pack(side="left", padx=4)

        self.btn_web_toggle = theme.make_button(
            pills, "🌐 Web: ON", self._on_toggle_web_clicked, bg=theme.ACCENT_BLUE, padx=10, pady=4, font=theme.FONT_BADGE
        )
        self.btn_web_toggle.pack(side="left", padx=(6, 4))

        self.btn_toggle_offline = theme.make_button(
            pills, "🔒 Force Offline", self._on_toggle_offline_clicked, bg=theme.BG_SURFACE_ALT, padx=10, pady=4, font=theme.FONT_BADGE
        )
        self.btn_toggle_offline.pack(side="left", padx=4)

        # Content View Stack
        self.content_area = tk.Frame(right_pane, bg=theme.BG_APP)
        self.content_area.pack(fill="both", expand=True, padx=16, pady=14)

        self._build_chat_view()
        self._build_memory_view()
        self._build_documents_view()
        self._build_tools_view()
        self._build_planner_view()
        self._build_status_view()
        self._build_settings_view()
        self._build_about_view()

    def show_view(self, view_key: str) -> None:
        """Switches active main workspace view and highlights sidebar navigation."""
        if view_key not in self._views:
            return
        self._active_view_key = view_key
        for k, frame in self._views.items():
            if k == view_key:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()

        for k, btn in self._nav_buttons.items():
            if k == view_key:
                btn.configure(bg=theme.BG_NAV_ACTIVE, fg="#ffffff")
            else:
                btn.configure(bg=theme.BG_SIDEBAR, fg=theme.TEXT_SECONDARY)

        for k, label, subtitle in self.NAV_ITEMS:
            if k == view_key:
                self.header_title_lbl.configure(text=label.strip())
                self.header_sub_lbl.configure(text=subtitle)
                break

        # Refresh live view contents when entered
        if view_key == "memory":
            self._refresh_memory_view()
        elif view_key == "documents":
            self._refresh_documents_view()
        elif view_key == "tools":
            self._refresh_tools_audit()
        elif view_key == "status":
            self._refresh_status_view()
        elif view_key == "settings":
            self._refresh_settings_models()

    # ------------------------------------------------------------------
    # View 1: Chat
    # ------------------------------------------------------------------
    def _build_chat_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["chat"] = view

        # Welcome Banner + 4 Interactive Quick-Action Cards
        hero = theme.make_glass_card(view, bg=theme.BG_SURFACE, padx=16, pady=12)
        hero.pack(fill="x", pady=(0, 10))

        top_row = tk.Frame(hero, bg=theme.BG_SURFACE)
        top_row.pack(fill="x")

        self.welcome_lbl = tk.Label(
            top_row,
            text="Welcome to OfflineMind",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            font=("Segoe UI", 14, "bold"),
        )
        self.welcome_lbl.pack(side="left")

        action_strip = tk.Frame(top_row, bg=theme.BG_SURFACE)
        action_strip.pack(side="right")
        theme.make_button(action_strip, "🗑️ New Chat", self._on_new_chat_clicked, bg=theme.BG_SURFACE_ALT, pady=4).pack(side="left", padx=4)
        theme.make_button(action_strip, "📋 Copy Last", self._copy_last_reply, bg=theme.BG_SURFACE_ALT, pady=4).pack(side="left", padx=4)

        tk.Label(
            hero,
            text="Your private AI assistant. Ask questions, explore documents, remember important information, and organize tasks.",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_MUTED,
            font=theme.FONT_SMALL,
        ).pack(anchor="w", pady=(2, 10))

        cards_row = tk.Frame(hero, bg=theme.BG_SURFACE)
        cards_row.pack(fill="x")
        quick_cards = [
            ("🧠 Ask Anything", "Focus chat prompt", lambda: self.entry_query.focus_set()),
            ("💾 Remember Fact", "Save a personal memory", lambda: self._prefill_chat("Remember that ")),
            ("📄 Use Documents", "Attach file for RAG", self._on_attach_clicked),
            ("⚡ Plan & Execute", "Open multi-step planner", lambda: self.show_view("planner")),
        ]
        for idx, (ctitle, cdesc, cb) in enumerate(quick_cards):
            card_btn = tk.Button(
                cards_row,
                text=f"{ctitle}\n{cdesc}",
                command=cb,
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_PRIMARY,
                activebackground=theme.BG_NAV_HOVER,
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                highlightbackground=theme.BORDER_GLASS,
                highlightthickness=1,
                cursor="hand2",
                font=("Segoe UI", 9, "bold"),
                justify="left",
                anchor="w",
                padx=12,
                pady=8,
            )
            card_btn.pack(side="left", fill="x", expand=True, padx=(0 if idx == 0 else 6, 0))

        # Chat Transcript Card
        chat_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, padx=10, pady=10)
        chat_card.pack(fill="both", expand=True, pady=(0, 10))

        self.chat_display = scrolledtext.ScrolledText(
            chat_card,
            wrap="word",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY,
            insertbackground=theme.TEXT_PRIMARY,
            relief="flat",
            bd=0,
            padx=10,
            pady=8,
        )
        self.chat_display.pack(fill="both", expand=True)
        self.chat_display.config(state="disabled")

        self.chat_display.tag_config("user_header", foreground=theme.ACCENT_BLUE_LIGHT, font=("Segoe UI", 10, "bold"))
        self.chat_display.tag_config("user_body", foreground=theme.TEXT_PRIMARY, font=theme.FONT_BODY)
        self.chat_display.tag_config("ai_header", foreground=theme.ACCENT_PURPLE_LIGHT, font=("Segoe UI", 10, "bold"))
        self.chat_display.tag_config("ai_body", foreground=theme.TEXT_PRIMARY, font=theme.FONT_BODY, spacing2=2)
        self.chat_display.tag_config("md_h1", foreground="#ffffff", font=("Segoe UI", 13, "bold"), spacing1=6, spacing3=3)
        self.chat_display.tag_config("md_h2", foreground=theme.ACCENT_PURPLE_LIGHT, font=("Segoe UI", 11, "bold"), spacing1=5, spacing3=2)
        self.chat_display.tag_config("md_h3", foreground=theme.ACCENT_BLUE_LIGHT, font=("Segoe UI", 10, "bold"), spacing1=4, spacing3=2)
        self.chat_display.tag_config("md_bold", foreground="#ffffff", font=("Segoe UI", 10, "bold"))
        self.chat_display.tag_config("md_italic", foreground=theme.TEXT_SECONDARY, font=("Segoe UI", 10, "italic"))
        self.chat_display.tag_config("md_code", foreground="#c4b5fd", background="#1c2135", font=theme.FONT_MONO)
        self.chat_display.tag_config(
            "md_code_block",
            foreground="#e2e8f0",
            background="#0d111b",
            font=theme.FONT_MONO,
            lmargin1=14,
            lmargin2=14,
            rmargin=14,
            spacing1=3,
            spacing3=3,
        )
        self.chat_display.tag_config("md_bullet", foreground=theme.TEXT_PRIMARY, font=theme.FONT_BODY, lmargin1=14, lmargin2=26, spacing2=2)
        self.chat_display.tag_config("provenance", foreground=theme.TEXT_MUTED, font=("Segoe UI", 8, "italic"))

        # Input Bar Card
        input_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, border=theme.BORDER_GLASS, padx=10, pady=8)
        input_card.pack(fill="x")

        self.attach_bar = tk.Frame(input_card, bg=theme.BG_SURFACE)
        self.attach_lbl = tk.Label(self.attach_bar, text="", bg=theme.BG_SURFACE, fg=theme.WARNING, font=theme.FONT_BADGE)
        self.attach_lbl.pack(side="left")
        theme.make_button(self.attach_bar, "✕", self._clear_attachment, bg=theme.BG_SURFACE_ALT, padx=6, pady=1, font=theme.FONT_BADGE).pack(
            side="left", padx=(6, 0)
        )

        row = tk.Frame(input_card, bg=theme.BG_SURFACE)
        row.pack(fill="x")

        theme.make_button(row, "📎 Attach", self._on_attach_clicked, bg=theme.BG_SURFACE_ALT, padx=10, pady=6).pack(side="left", padx=(0, 8))

        self.entry_query = tk.Entry(
            row,
            bg=theme.BG_INPUT,
            fg=theme.TEXT_PRIMARY,
            insertbackground="#ffffff",
            font=("Segoe UI", 11),
            relief="flat",
            highlightthickness=1,
            highlightbackground=theme.BORDER_GLASS,
            highlightcolor=theme.BORDER_FOCUS,
        )
        self.entry_query.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        self.entry_query.bind("<Return>", lambda _e: self._on_send_clicked())
        self.after(100, lambda: self.entry_query.focus_set())

        self.btn_stop = theme.make_button(row, "⏹ Stop", self._on_stop_clicked, bg=theme.BG_SURFACE_ALT, state="disabled", padx=10, pady=6)
        self.btn_stop.pack(side="left", padx=(0, 8))

        theme.make_button(row, "Send ➤", self._on_send_clicked, bg=theme.ACCENT_PURPLE, padx=16, pady=6, font=("Segoe UI", 10, "bold")).pack(
            side="right"
        )

    def _prefill_chat(self, text: str) -> None:
        self.show_view("chat")
        self.entry_query.delete(0, tk.END)
        self.entry_query.insert(0, text)
        self.entry_query.focus_set()

    def _copy_last_reply(self) -> None:
        if not self._last_assistant_reply:
            return
        self.clipboard_clear()
        self.clipboard_append(self._last_assistant_reply)

    def _on_attach_clicked(self) -> None:
        f_path = filedialog.askopenfilename(
            parent=self,
            title="Attach Document for RAG",
            filetypes=[("Supported Files", "*.pdf;*.txt;*.md;*.docx;*.py;*.json;*.csv"), ("All Files", "*.*")],
        )
        if f_path:
            self._attached_doc_path = f_path
            self.attach_lbl.configure(text=f"📄 Attached: {Path(f_path).name}")
            self.attach_bar.pack(fill="x", pady=(0, 6))

    def _clear_attachment(self) -> None:
        self._attached_doc_path = None
        self.attach_lbl.configure(text="")
        self.attach_bar.pack_forget()

    def _on_new_chat_clicked(self) -> None:
        self.orchestrator.memory_mgr.clear_short_term()
        self.chat_display.config(state="normal")
        self.chat_display.delete("1.0", tk.END)
        self.chat_display.config(state="disabled")
        self._append_assistant_message("Started a fresh conversation. Short-term context cleared.", provenance="New Session")

    def _on_stop_clicked(self) -> None:
        self._stop_stream_event.set()
        self.btn_stop.config(state="disabled")

    def _on_send_clicked(self) -> None:
        query = self.entry_query.get().strip()
        if not query:
            return

        attached_doc = self._attached_doc_path
        self._clear_attachment()
        self.entry_query.delete(0, tk.END)

        display_q = f"{query}  [Attached: {Path(attached_doc).name}]" if attached_doc else query
        self._append_user_message(display_q)
        self.btn_stop.config(state="normal")
        self._stop_stream_event.clear()

        def worker() -> None:
            if attached_doc and Path(attached_doc).is_file():
                try:
                    self.orchestrator.vector_store.add_document(Path(attached_doc))
                except Exception as exc:
                    self._safe_after(lambda err=exc: self._append_stream_chunk(f"\n[Attachment ingestion warning: {err}]\n"))

            self._safe_after(self._prepare_assistant_bubble)
            collected: list[str] = []
            try:
                for chunk in self.orchestrator.process_query_stream(
                    query=query,
                    permit_web=self.web_enabled_var.get(),
                    attached_doc_path=attached_doc,
                    confirmation_callback=self._request_tool_approval_threadsafe,
                ):
                    if self._stop_stream_event.is_set():
                        self._safe_after(lambda: self._append_stream_chunk("\n[⏹ Generation stopped by user.]"))
                        break
                    collected.append(chunk)
                    self._safe_after(lambda c=chunk: self._append_stream_chunk(c))
            except Exception as exc:
                self._safe_after(lambda err=exc: self._append_stream_chunk(f"\n[Error: {err}]"))

            self._last_assistant_reply = "".join(collected).strip()
            self._safe_after(lambda: self._finish_assistant_stream(None))
            self._safe_after(lambda: self.btn_stop.config(state="disabled"))
            self._safe_after(self._update_status_badges)

        threading.Thread(target=worker, daemon=True).start()

    def _append_user_message(self, text: str) -> None:
        self.chat_display.config(state="normal")
        self.chat_display.insert(tk.END, "\nYou\n", "user_header")
        self.chat_display.insert(tk.END, f"{text}\n", "user_body")
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")

    def _prepare_assistant_bubble(self) -> None:
        self.chat_display.config(state="normal")
        self.chat_display.insert(tk.END, "\nOfflineMind\n", "ai_header")
        self._stream_chunks = []
        self._stream_start_index = self.chat_display.index("end-1c")
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")

    def _append_stream_chunk(self, chunk: str) -> None:
        self.chat_display.config(state="normal")
        self._stream_chunks.append(chunk)
        self.chat_display.insert(tk.END, chunk, "ai_body")
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")

    def _insert_inline_markdown(self, line: str, base_tag: str = "ai_body") -> None:
        """Inserts a single line into chat_display, rendering bold, italic, and inline code cleanly."""
        import re as _re

        # Render markdown links `[label](url)` cleanly without noisy raw brackets
        clean_line = _re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", line)
        pattern = _re.compile(r"(\*\*[^*\n]+?\*\*|__[^_\n]+?__|`[^`\n]+?`|\*[^*\n]+?\*)")
        pos = 0
        for match in pattern.finditer(clean_line):
            if match.start() > pos:
                self.chat_display.insert(tk.END, clean_line[pos:match.start()], (base_tag,))
            token = match.group(0)
            if (token.startswith("**") and token.endswith("**")) or (token.startswith("__") and token.endswith("__")):
                self.chat_display.insert(tk.END, token[2:-2], (base_tag, "md_bold"))
            elif token.startswith("`") and token.endswith("`"):
                self.chat_display.insert(tk.END, f" {token[1:-1]} ", (base_tag, "md_code"))
            elif token.startswith("*") and token.endswith("*"):
                self.chat_display.insert(tk.END, token[1:-1], (base_tag, "md_italic"))
            pos = match.end()
        if pos < len(clean_line):
            self.chat_display.insert(tk.END, clean_line[pos:], (base_tag,))

    def _insert_markdown_text(self, text: str) -> None:
        """Formats headings, lists, inline emphasis, and code blocks cleanly without raw markdown clutter."""
        import re as _re

        normalized = _re.sub(r"\n{3,}", "\n\n", text.strip())
        if not normalized:
            return

        lines = normalized.splitlines()
        in_code_block = False
        for idx, raw_line in enumerate(lines):
            stripped = raw_line.strip()
            if stripped.startswith("```"):
                in_code_block = not in_code_block
                continue

            if in_code_block:
                self.chat_display.insert(tk.END, f"{raw_line}\n", "md_code_block")
                continue

            h_match = _re.match(r"^(#{1,4})\s+(.+)$", stripped)
            if h_match:
                level = len(h_match.group(1))
                tag = "md_h1" if level == 1 else ("md_h2" if level == 2 else "md_h3")
                heading_text = _re.sub(r"\*\*(.+?)\*\*", r"\1", h_match.group(2)).strip()
                self.chat_display.insert(tk.END, f"{heading_text}\n", tag)
                continue

            bullet_match = _re.match(r"^\s*[-*•]\s+(.+)$", raw_line)
            if bullet_match:
                self.chat_display.insert(tk.END, "  •  ", ("md_bullet",))
                self._insert_inline_markdown(bullet_match.group(1), base_tag="md_bullet")
                self.chat_display.insert(tk.END, "\n", ("md_bullet",))
                continue

            num_match = _re.match(r"^\s*(\d+\.)\s+(.+)$", raw_line)
            if num_match:
                self.chat_display.insert(tk.END, f"  {num_match.group(1)} ", ("md_bullet", "md_bold"))
                self._insert_inline_markdown(num_match.group(2), base_tag="md_bullet")
                self.chat_display.insert(tk.END, "\n", ("md_bullet",))
                continue

            self._insert_inline_markdown(raw_line, base_tag="ai_body")
            if idx < len(lines) - 1:
                self.chat_display.insert(tk.END, "\n", "ai_body")

    def _finish_assistant_stream(self, provenance: Optional[str] = None) -> None:
        self.chat_display.config(state="normal")
        if self._stream_start_index and self._stream_chunks:
            full_text = "".join(self._stream_chunks).strip()
            try:
                self.chat_display.delete(self._stream_start_index, "end-1c")
                self._insert_markdown_text(full_text)
            except Exception:
                pass
        self._stream_chunks = []
        self._stream_start_index = None
        self.chat_display.insert(tk.END, "\n")
        if provenance:
            self.chat_display.insert(tk.END, f"[{provenance}]\n", "provenance")
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")

    def _append_assistant_message(self, text: str, provenance: Optional[str] = None) -> None:
        self.chat_display.config(state="normal")
        self.chat_display.insert(tk.END, "\nOfflineMind\n", "ai_header")
        self._insert_markdown_text(text)
        self.chat_display.insert(tk.END, "\n")
        if provenance:
            self.chat_display.insert(tk.END, f"[{provenance}]\n", "provenance")
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")

    # ------------------------------------------------------------------
    # View 2: Memory Management
    # ------------------------------------------------------------------
    def _build_memory_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["memory"] = view

        top_bar = theme.make_glass_card(view, padx=14, pady=10)
        top_bar.pack(fill="x", pady=(0, 10))

        self.mem_search_entry = tk.Entry(
            top_bar,
            bg=theme.BG_INPUT,
            fg=theme.TEXT_PRIMARY,
            insertbackground="#ffffff",
            relief="flat",
            highlightthickness=1,
            highlightbackground=theme.BORDER_GLASS,
            highlightcolor=theme.BORDER_FOCUS,
            font=theme.FONT_BODY,
        )
        self.mem_search_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.mem_search_entry.bind("<KeyRelease>", lambda _e: self._refresh_memory_view())

        theme.make_button(top_bar, "+ Add Memory", self._add_memory_dialog, bg=theme.ACCENT_PURPLE).pack(side="left", padx=4)
        theme.make_button(top_bar, "✏️ Edit", self._edit_selected_memory, bg=theme.ACCENT_BLUE).pack(side="left", padx=4)
        theme.make_button(top_bar, "🗑️ Forget", self._forget_selected_memory, bg=theme.DANGER, hover_bg="#dc2626").pack(side="left", padx=4)

        table_card = theme.make_glass_card(view, padx=10, pady=10)
        table_card.pack(fill="both", expand=True, pady=(0, 10))

        self.mem_tree = ttk.Treeview(table_card, columns=("Key", "Value"), show="headings", style="Dark.Treeview")
        self.mem_tree.heading("Key", text="Memory Key")
        self.mem_tree.heading("Value", text="Stored Value")
        self.mem_tree.column("Key", width=220)
        self.mem_tree.column("Value", width=560)
        mem_scroll = ttk.Scrollbar(table_card, orient="vertical", command=self.mem_tree.yview, style="Dark.Vertical.TScrollbar")
        self.mem_tree.configure(yscrollcommand=mem_scroll.set)
        self.mem_tree.pack(side="left", fill="both", expand=True)
        mem_scroll.pack(side="right", fill="y")

        actions_card = theme.make_glass_card(view, padx=14, pady=10)
        actions_card.pack(fill="x")
        theme.make_button(actions_card, "📤 Export JSON", self._export_memory_action, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=(0, 6))
        theme.make_button(actions_card, "📥 Import JSON", self._import_memory_action, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=6)
        theme.make_button(actions_card, "💾 Save Chat Session", self._save_chat_session_action, bg=theme.ACCENT_BLUE).pack(side="left", padx=6)
        theme.make_button(actions_card, "🧹 Clear All Memory", self._clear_all_memory_action, bg=theme.DANGER, hover_bg="#dc2626").pack(
            side="right"
        )
        self.mem_sessions_lbl = tk.Label(actions_card, text="Saved Sessions: 0", bg=theme.BG_SURFACE, fg=theme.TEXT_MUTED, font=theme.FONT_SMALL)
        self.mem_sessions_lbl.pack(side="right", padx=12)

    def _refresh_memory_view(self) -> None:
        for row_id in self.mem_tree.get_children():
            self.mem_tree.delete(row_id)
        needle = self.mem_search_entry.get().strip().lower()
        facts = self.orchestrator.memory_mgr.get_all_facts()
        for k, v in facts.items():
            if not needle or needle in str(k).lower() or needle in str(v).lower():
                self.mem_tree.insert("", "end", values=(k, str(v)))
        sessions = self.orchestrator.memory_mgr.list_saved_sessions()
        self.mem_sessions_lbl.configure(text=f"Saved Sessions: {len(sessions)}")

    def _add_memory_dialog(self) -> None:
        key = simpledialog.askstring("Add Memory", "Memory key (e.g. user_name, favorite_language):", parent=self)
        if not key or not key.strip():
            return
        val = simpledialog.askstring("Add Memory", f"Value for '{key.strip()}':", parent=self)
        if val is None or not val.strip():
            return
        self.orchestrator.memory_mgr.remember_fact(key.strip(), val.strip())
        self._refresh_memory_view()

    def _edit_selected_memory(self) -> None:
        sel = self.mem_tree.selection()
        if not sel:
            messagebox.showinfo("Select Memory", "Select a memory row to edit.", parent=self)
            return
        key, old_val = self.mem_tree.item(sel[0])["values"]
        new_val = simpledialog.askstring("Edit Memory", f"Update value for '{key}':", initialvalue=str(old_val), parent=self)
        if new_val is not None and new_val.strip():
            self.orchestrator.memory_mgr.remember_fact(str(key), new_val.strip())
            self._refresh_memory_view()

    def _forget_selected_memory(self) -> None:
        sel = self.mem_tree.selection()
        if not sel:
            return
        key = str(self.mem_tree.item(sel[0])["values"][0])
        self.orchestrator.memory_mgr.forget_fact(key)
        self._refresh_memory_view()

    def _export_memory_action(self) -> None:
        f_path = filedialog.asksaveasfilename(parent=self, title="Export Memory JSON", defaultextension=".json", filetypes=[("JSON", "*.json")])
        if f_path:
            self.orchestrator.memory_mgr.export_memory(Path(f_path))
            messagebox.showinfo("Exported", f"Memory exported to {Path(f_path).name}.", parent=self)

    def _import_memory_action(self) -> None:
        f_path = filedialog.askopenfilename(parent=self, title="Import Memory JSON", filetypes=[("JSON", "*.json")])
        if f_path:
            self.orchestrator.memory_mgr.import_memory(Path(f_path))
            self._refresh_memory_view()
            messagebox.showinfo("Imported", f"Imported memory from {Path(f_path).name}.", parent=self)

    def _save_chat_session_action(self) -> None:
        title = simpledialog.askstring("Save Session", "Enter a title for the current chat session:", parent=self)
        if title and title.strip():
            sid = self.orchestrator.memory_mgr.save_session(title.strip())
            self._refresh_memory_view()
            messagebox.showinfo("Saved", f"Session saved ({sid}).", parent=self)

    def _clear_all_memory_action(self) -> None:
        if messagebox.askyesno("Confirm Clear All", "Permanently wipe all long-term facts, short-term turns, and saved sessions?", parent=self):
            self.orchestrator.memory_mgr.clear_all_memory()
            self._refresh_memory_view()

    # ------------------------------------------------------------------
    # View 3: Documents (RAG)
    # ------------------------------------------------------------------
    def _build_documents_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["documents"] = view

        upload_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, border=theme.ACCENT_PURPLE, padx=16, pady=14)
        upload_card.pack(fill="x", pady=(0, 10))
        tk.Label(
            upload_card,
            text="☁️ Upload & Index Local Documents for Offline RAG",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_CARD_TITLE,
        ).pack(side="left")
        theme.make_button(upload_card, "➕ Upload Document...", self._upload_document_action, bg=theme.ACCENT_PURPLE).pack(side="right")

        list_card = theme.make_glass_card(view, padx=10, pady=10)
        list_card.pack(fill="both", expand=True, pady=(0, 10))

        cols = ("Doc ID", "File Name", "Type", "Chunks", "Chars")
        self.doc_tree = ttk.Treeview(list_card, columns=cols, show="headings", style="Dark.Treeview")
        for c in cols:
            self.doc_tree.heading(c, text=c)
        self.doc_tree.column("Doc ID", width=120)
        self.doc_tree.column("File Name", width=320)
        self.doc_tree.column("Type", width=80)
        self.doc_tree.column("Chunks", width=80)
        self.doc_tree.column("Chars", width=100)
        doc_scroll = ttk.Scrollbar(list_card, orient="vertical", command=self.doc_tree.yview, style="Dark.Vertical.TScrollbar")
        self.doc_tree.configure(yscrollcommand=doc_scroll.set)
        self.doc_tree.pack(side="left", fill="both", expand=True)
        doc_scroll.pack(side="right", fill="y")

        doc_actions = tk.Frame(view, bg=theme.BG_APP)
        doc_actions.pack(fill="x", pady=(0, 10))
        theme.make_button(doc_actions, "🗑️ Delete Selected Document", self._delete_selected_doc_action, bg=theme.DANGER, hover_bg="#dc2626").pack(
            side="left"
        )
        theme.make_button(doc_actions, "🔄 Refresh", self._refresh_documents_view, bg=theme.BG_SURFACE_ALT).pack(side="right")

        # Retrieval Tester
        search_card = theme.make_glass_card(view, padx=12, pady=10)
        search_card.pack(fill="x")
        top_s = tk.Frame(search_card, bg=theme.BG_SURFACE)
        top_s.pack(fill="x", pady=(0, 6))
        self.rag_query_entry = tk.Entry(
            top_s,
            bg=theme.BG_INPUT,
            fg=theme.TEXT_PRIMARY,
            insertbackground="#ffffff",
            relief="flat",
            highlightthickness=1,
            highlightbackground=theme.BORDER_GLASS,
            font=theme.FONT_BODY,
        )
        self.rag_query_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.rag_query_entry.bind("<Return>", lambda _e: self._search_rag_chunks())
        theme.make_button(top_s, "🔍 Search Chunks", self._search_rag_chunks, bg=theme.ACCENT_BLUE).pack(side="right")

        self.rag_results_box = scrolledtext.ScrolledText(
            search_card, height=6, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, relief="flat", state="disabled"
        )
        self.rag_results_box.pack(fill="x")

    def _refresh_documents_view(self) -> None:
        for row_id in self.doc_tree.get_children():
            self.doc_tree.delete(row_id)
        for d in self.orchestrator.vector_store.list_documents():
            self.doc_tree.insert(
                "",
                "end",
                values=(d["doc_id"][:12], d["name"], d.get("extension", ""), d.get("chunk_count", 0), d.get("char_count", 0)),
            )
        self._update_status_badges()

    def _upload_document_action(self) -> None:
        f_path = filedialog.askopenfilename(
            parent=self,
            title="Select Document for Offline RAG",
            filetypes=[("Supported Files", "*.pdf;*.txt;*.docx;*.md;*.py;*.json;*.csv"), ("All Files", "*.*")],
        )
        if not f_path:
            return

        def worker() -> None:
            try:
                self.orchestrator.vector_store.add_document(Path(f_path))
                self.after(0, self._refresh_documents_view)
                self.after(0, lambda: messagebox.showinfo("Document Indexed", f"Ingested '{Path(f_path).name}' into RAG store.", parent=self))
            except Exception as exc:
                self.after(0, lambda e=exc: messagebox.showerror("Ingestion Error", str(e), parent=self))

        threading.Thread(target=worker, daemon=True).start()

    def _delete_selected_doc_action(self) -> None:
        sel = self.doc_tree.selection()
        if not sel:
            return
        prefix = str(self.doc_tree.item(sel[0])["values"][0])
        for d in self.orchestrator.vector_store.list_documents():
            if d["doc_id"].startswith(prefix):
                self.orchestrator.vector_store.delete_document(d["doc_id"])
                break
        self._refresh_documents_view()

    def _search_rag_chunks(self) -> None:
        q = self.rag_query_entry.get().strip()
        if not q:
            return
        hits = self.orchestrator.vector_store.search_ranked(q, top_k=4, min_score=0.1)
        self.rag_results_box.configure(state="normal")
        self.rag_results_box.delete("1.0", tk.END)
        if not hits:
            self.rag_results_box.insert(tk.END, "No matching document chunks found.\n")
        else:
            for idx, r in enumerate(hits, 1):
                self.rag_results_box.insert(
                    tk.END,
                    f"[{idx}] {r.doc_name} (Chunk #{r.chunk_index + 1}, Score={round(r.score, 3)}):\n{r.text.strip()[:260]}\n\n",
                )
        self.rag_results_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # View 4: Tools & Security Audit
    # ------------------------------------------------------------------
    def _build_tools_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["tools"] = view

        top_grid = tk.Frame(view, bg=theme.BG_APP)
        top_grid.pack(fill="x", pady=(0, 10))

        # Left: Tool Catalog
        left_card = theme.make_glass_card(top_grid, padx=12, pady=10)
        left_card.pack(side="left", fill="both", expand=True, padx=(0, 8))
        tk.Label(left_card, text="Registered Sandboxed Tools", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 6)
        )
        self.tool_listbox = tk.Listbox(
            left_card, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, selectbackground=theme.ACCENT_PURPLE, relief="flat", height=7, font=theme.FONT_SMALL
        )
        self.tool_listbox.pack(fill="both", expand=True)
        self._tools_catalog = self.orchestrator.tool_mgr.list_tools()
        for t in self._tools_catalog:
            tag = " [Approval Required]" if t["is_dangerous"] or t["name"] == "write_file" else " [Safe]"
            self.tool_listbox.insert(tk.END, f"{t['name']}{tag}")
        if self._tools_catalog:
            self.tool_listbox.selection_set(0)
        self.tool_listbox.bind("<<ListboxSelect>>", lambda _e: self._on_tool_selected())

        # Right: Tool Runner Form
        right_card = theme.make_glass_card(top_grid, padx=14, pady=10)
        right_card.pack(side="right", fill="both", expand=True, padx=(8, 0))
        self.tool_desc_lbl = tk.Label(right_card, text="", bg=theme.BG_SURFACE, fg=theme.TEXT_MUTED, font=theme.FONT_SMALL, wraplength=420, justify="left")
        self.tool_desc_lbl.pack(anchor="w", pady=(0, 8))

        tk.Label(right_card, text="Argument (expression / file path / app name):", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(
            anchor="w"
        )
        arg_row = tk.Frame(right_card, bg=theme.BG_SURFACE)
        arg_row.pack(fill="x", pady=(2, 6))
        self.tool_arg_entry = tk.Entry(arg_row, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, insertbackground="#ffffff", relief="flat", font=theme.FONT_BODY)
        self.tool_arg_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        theme.make_button(arg_row, "Browse...", self._browse_tool_path, bg=theme.BG_SURFACE_ALT, pady=3).pack(side="right")

        tk.Label(right_card, text="Content (only for write_file):", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(anchor="w")
        self.tool_content_entry = tk.Entry(right_card, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, insertbackground="#ffffff", relief="flat", font=theme.FONT_BODY)
        self.tool_content_entry.pack(fill="x", ipady=4, pady=(2, 8))

        theme.make_button(right_card, "▶ Run Selected Tool", self._run_selected_tool, bg=theme.ACCENT_PURPLE).pack(anchor="e")

        # Output + Real Audit Log
        out_card = theme.make_glass_card(view, padx=12, pady=10)
        out_card.pack(fill="both", expand=True)
        hdr = tk.Frame(out_card, bg=theme.BG_SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="Tool Execution Output & Recent Security Audit Events", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            side="left"
        )
        theme.make_button(hdr, "🔄 Refresh Audit", self._refresh_tools_audit, bg=theme.BG_SURFACE_ALT, pady=3).pack(side="right")

        self.tool_output_box = scrolledtext.ScrolledText(
            out_card, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, font=theme.FONT_MONO, relief="flat", state="disabled"
        )
        self.tool_output_box.pack(fill="both", expand=True)
        self._on_tool_selected()

    def _on_tool_selected(self) -> None:
        sel = self.tool_listbox.curselection()
        if not sel:
            return
        meta = self._tools_catalog[sel[0]]
        self.tool_desc_lbl.configure(text=f"{meta['name']}: {meta['description']}")

    def _browse_tool_path(self) -> None:
        f_path = filedialog.askopenfilename(parent=self, title="Select File Path")
        if f_path:
            self.tool_arg_entry.delete(0, tk.END)
            self.tool_arg_entry.insert(0, f_path)

    def _run_selected_tool(self) -> None:
        sel = self.tool_listbox.curselection()
        if not sel:
            return
        tool_name = self._tools_catalog[sel[0]]["name"]
        arg_val = self.tool_arg_entry.get().strip()
        content_val = self.tool_content_entry.get()

        args: Dict[str, Any] = {}
        if tool_name == "calculator":
            args = {"expression": arg_val}
        elif tool_name == "app_launcher":
            args = {"app_name": arg_val or "notepad"}
        elif tool_name in ("read_file", "delete_file"):
            args = {"path": arg_val}
        elif tool_name == "write_file":
            args = {"path": arg_val, "content": content_val}

        def worker() -> None:
            res = self.orchestrator._execute_tool_with_confirmation(
                tool_name,
                args,
                confirmation_callback=self._request_tool_approval_threadsafe,
            )
            msg = f"[{tool_name}] success={res.success}\noutput={res.output}\nerror={res.error}\n"
            self._safe_after(lambda m=msg: self._display_tool_result_and_audit(m))

        threading.Thread(target=worker, daemon=True).start()

    def _display_tool_result_and_audit(self, result_text: str) -> None:
        self._refresh_tools_audit(prefix=result_text + "\n--- Recent Audit Events ---\n")

    def _refresh_tools_audit(self, prefix: str = "") -> None:
        audit_path = self.orchestrator.tool_mgr.audit_log_path
        lines: list[str] = []
        if audit_path.exists():
            try:
                raw_lines = audit_path.read_text(encoding="utf-8", errors="replace").splitlines()
                for line in raw_lines[-15:]:
                    try:
                        ev = json.loads(line)
                        lines.append(
                            f"{ev.get('timestamp', '')[:19]} | {ev.get('event_type')} | "
                            f"{ev.get('tool_name')} ({ev.get('operation')}) | {ev.get('outcome')} | {ev.get('reason')}"
                        )
                    except Exception:
                        pass
            except Exception as exc:
                lines.append(f"Unable to read audit log: {exc}")
        else:
            lines.append("No tool audit events recorded yet.")

        self.tool_output_box.configure(state="normal")
        self.tool_output_box.delete("1.0", tk.END)
        if prefix:
            self.tool_output_box.insert(tk.END, prefix)
        self.tool_output_box.insert(tk.END, "\n".join(lines) + "\n")
        self.tool_output_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # View 5: Task Planner
    # ------------------------------------------------------------------
    def _build_planner_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["planner"] = view

        top_card = theme.make_glass_card(view, padx=14, pady=12)
        top_card.pack(fill="x", pady=(0, 10))
        tk.Label(top_card, text="Task Goal:", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(anchor="w")

        row = tk.Frame(top_card, bg=theme.BG_SURFACE)
        row.pack(fill="x", pady=(4, 0))
        self.planner_goal_entry = tk.Entry(row, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, insertbackground="#ffffff", relief="flat", font=theme.FONT_BODY)
        self.planner_goal_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.planner_goal_entry.insert(0, "Build a Python script to organize notes")

        theme.make_button(row, "⚡ Generate Plan", self._generate_plan_action, bg=theme.ACCENT_BLUE).pack(side="left", padx=(0, 6))
        theme.make_button(row, "▶ Execute Plan", self._execute_plan_action, bg=theme.ACCENT_PURPLE).pack(side="right")

        steps_card = theme.make_glass_card(view, padx=10, pady=10)
        steps_card.pack(fill="both", expand=True, pady=(0, 10))
        cols = ("ID", "Step", "Action Type", "Tool", "State", "Description")
        self.plan_tree = ttk.Treeview(steps_card, columns=cols, show="headings", style="Dark.Treeview")
        for c in cols:
            self.plan_tree.heading(c, text=c)
        self.plan_tree.column("ID", width=45)
        self.plan_tree.column("Step", width=160)
        self.plan_tree.column("Action Type", width=95)
        self.plan_tree.column("Tool", width=95)
        self.plan_tree.column("State", width=95)
        self.plan_tree.column("Description", width=340)
        self.plan_tree.pack(fill="both", expand=True)

        log_card = theme.make_glass_card(view, padx=10, pady=8)
        log_card.pack(fill="x")
        self.plan_log_box = scrolledtext.ScrolledText(
            log_card, height=7, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, relief="flat", state="disabled"
        )
        self.plan_log_box.pack(fill="x")

    def _render_plan_tree(self) -> None:
        for row_id in self.plan_tree.get_children():
            self.plan_tree.delete(row_id)
        if not self._current_plan:
            return
        for s in self._current_plan.steps:
            self.plan_tree.insert("", "end", values=(s.step_id, s.title, s.action_type, s.tool_name or "LLM/Local", s.state.value, s.description))

    def _generate_plan_action(self) -> None:
        goal = self.planner_goal_entry.get().strip()
        if not goal:
            return
        self._current_plan = TaskPlanner.create_plan_for_goal(goal)
        self._render_plan_tree()

    def _execute_plan_action(self) -> None:
        goal = self.planner_goal_entry.get().strip()
        if not goal:
            return
        if not self._current_plan or self._current_plan.goal != goal:
            self._current_plan = TaskPlanner.create_plan_for_goal(goal)
            self._render_plan_tree()

        plan = self._current_plan
        self.plan_log_box.configure(state="normal")
        self.plan_log_box.delete("1.0", tk.END)
        self.plan_log_box.configure(state="disabled")

        def worker() -> None:
            step_cb = lambda _step, prompt: self._request_tool_approval_threadsafe(prompt)
            for update in self.orchestrator.agent_executor.execute_plan_stream(
                plan,
                custom_action_handler=lambda step: self.orchestrator._execute_plan_step(step, goal=goal),
                confirmation_callback=step_cb,
            ):
                self._safe_after(lambda u=update: self._append_plan_log(u))
                self._safe_after(self._render_plan_tree)

        threading.Thread(target=worker, daemon=True).start()

    def _append_plan_log(self, chunk: str) -> None:
        self.plan_log_box.configure(state="normal")
        self.plan_log_box.insert(tk.END, chunk)
        self.plan_log_box.see(tk.END)
        self.plan_log_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # View 6: System Status
    # ------------------------------------------------------------------
    def _build_status_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["status"] = view

        btn_bar = theme.make_glass_card(view, padx=14, pady=10)
        btn_bar.pack(fill="x", pady=(0, 10))
        theme.make_button(btn_bar, "🔄 Refresh Telemetry", self._refresh_status_view, bg=theme.ACCENT_BLUE).pack(side="left", padx=(0, 8))
        theme.make_button(btn_bar, "🔄 Sync Sources", self._on_sync_clicked, bg=theme.ACCENT_PURPLE).pack(side="left", padx=4)
        theme.make_button(btn_bar, "📜 Fact History", self._show_history_window, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=4)
        theme.make_button(btn_bar, "⚖️ Conflict Queue", self._show_review_window, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=4)

        card = theme.make_glass_card(view, padx=16, pady=14)
        card.pack(fill="both", expand=True)
        self.status_text = scrolledtext.ScrolledText(
            card, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, font=theme.FONT_MONO, relief="flat", state="disabled"
        )
        self.status_text.pack(fill="both", expand=True)

    def _refresh_status_view(self) -> None:
        sys_res = SystemInfoTool().execute()
        time_res = TimeTool().execute()
        llm_status = self.llm.model_mgr.get_status()
        net_online = self.monitor.is_online()
        sim_off = self.monitor.is_simulated_offline()

        lines = ["=== SYSTEM TELEMETRY ==="]
        if sys_res.success:
            for k, v in sys_res.output.items():
                lines.append(f"  {k}: {v}")
        if time_res.success:
            lines.append(f"  local_time: {time_res.output['local_time']} ({time_res.output['weekday']})")

        lines.extend(
            [
                "",
                "=== LOCAL MODEL & CONNECTIVITY ===",
                f"  provider: {llm_status.get('provider')}",
                f"  configured_model: {llm_status.get('configured_model')}",
                f"  ollama_available: {llm_status.get('is_available')}",
                f"  installed_models: {', '.join(llm_status.get('installed_models') or []) or 'None detected'}",
                f"  network_online: {net_online}",
                f"  simulated_offline: {sim_off}",
                f"  web_search_enabled: {self.web_enabled_var.get()}",
                "",
                "=== KNOWLEDGE, MEMORY & SECURITY ===",
                f"  verified_facts: {self.ke.count_facts()}",
                f"  pending_conflicts: {len(self.ke.get_review_queue('PENDING'))}",
                f"  indexed_rag_docs: {len(self.orchestrator.vector_store.list_documents())}",
                f"  long_term_memories: {len(self.orchestrator.memory_mgr.get_all_facts())}",
                f"  strict_tokens: {getattr(self.orchestrator.tool_mgr, 'strict_tokens', True)}",
            ]
        )

        self.status_text.configure(state="normal")
        self.status_text.delete("1.0", tk.END)
        self.status_text.insert(tk.END, "\n".join(lines) + "\n")
        self.status_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # View 7: Settings
    # ------------------------------------------------------------------
    def _build_settings_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["settings"] = view

        net_card = theme.make_glass_card(view, padx=16, pady=12)
        net_card.pack(fill="x", pady=(0, 10))
        tk.Label(net_card, text="Privacy & Network Controls", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 8)
        )
        tk.Checkbutton(
            net_card,
            text="Enable Web Intelligence (DuckDuckGo lookup when online)",
            variable=self.web_enabled_var,
            command=self._apply_web_checkbox,
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            selectcolor=theme.BG_INPUT,
            activebackground=theme.BG_SURFACE,
            activeforeground=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY,
        ).pack(anchor="w")
        tk.Checkbutton(
            net_card,
            text="Force Simulated Offline Mode (Blocks all outbound search/sync)",
            variable=self.sim_offline_var,
            command=self._apply_offline_checkbox,
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            selectcolor=theme.BG_INPUT,
            activebackground=theme.BG_SURFACE,
            activeforeground=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY,
        ).pack(anchor="w", pady=(4, 0))

        model_card = theme.make_glass_card(view, padx=16, pady=12)
        model_card.pack(fill="x", pady=(0, 10))
        tk.Label(model_card, text="Local Ollama Model Selection", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 8)
        )
        mrow = tk.Frame(model_card, bg=theme.BG_SURFACE)
        mrow.pack(fill="x")
        self.model_combo = ttk.Combobox(mrow, style="Dark.TCombobox", state="readonly", width=36)
        self.model_combo.pack(side="left", padx=(0, 8))
        theme.make_button(mrow, "Apply Model", self._apply_selected_model, bg=theme.ACCENT_PURPLE).pack(side="left", padx=4)
        theme.make_button(mrow, "🔄 Refresh List", self._refresh_settings_models, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=4)

        kb_card = theme.make_glass_card(view, padx=16, pady=12)
        kb_card.pack(fill="x")
        tk.Label(kb_card, text="Knowledge Base & SQLite Snapshots", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 8)
        )
        krow = tk.Frame(kb_card, bg=theme.BG_SURFACE)
        krow.pack(fill="x")
        theme.make_button(krow, "➕ Add Verified Fact", self._show_add_fact_window, bg=theme.ACCENT_BLUE).pack(side="left", padx=(0, 6))
        theme.make_button(krow, "📥 Import JSON Feed", self._show_import_window, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=6)
        theme.make_button(krow, "⚖️ Conflict Queue", self._show_review_window, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=6)
        theme.make_button(krow, "💾 Create DB Backup", self._create_backup_action, bg=theme.SUCCESS, hover_bg="#059669").pack(side="right")

    def _apply_web_checkbox(self) -> None:
        enabled = bool(self.web_enabled_var.get())
        self.orchestrator.set_web_search_enabled(enabled)
        self._update_status_badges()

    def _apply_offline_checkbox(self) -> None:
        sim = bool(self.sim_offline_var.get())
        self.monitor.set_simulated_offline(sim)
        self._update_status_badges()

    def _refresh_settings_models(self) -> None:
        models = []
        try:
            if self.llm.model_mgr.active_provider.is_available():
                models = self.llm.model_mgr.active_provider.list_models()
        except Exception:
            models = []
        active = self.llm.model_mgr.active_model
        if active and active not in models:
            models = [active] + models
        self.model_combo["values"] = models
        if active:
            self.model_combo.set(active)

    def _apply_selected_model(self) -> None:
        chosen = self.model_combo.get().strip()
        if not chosen:
            return
        self.llm.model_mgr.switch_model(chosen)
        self.llm.model = chosen
        self._update_status_badges()
        messagebox.showinfo("Model Updated", f"Active local model switched to '{chosen}'.", parent=self)

    def _create_backup_action(self) -> None:
        try:
            snap = self.bm.create_backup(tag="manual_gui")
            messagebox.showinfo("Backup Created", f"Snapshot saved:\n{snap.name}", parent=self)
        except Exception as exc:
            messagebox.showerror("Backup Failed", str(exc), parent=self)

    # ------------------------------------------------------------------
    # View 8: About
    # ------------------------------------------------------------------
    def _build_about_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["about"] = view

        card = theme.make_glass_card(view, padx=20, pady=18)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="🧠 OfflineMind — Personal AI Assistant", bg=theme.BG_SURFACE, fg=theme.TEXT_PRIMARY, font=("Segoe UI", 16, "bold")).pack(
            anchor="w"
        )
        tk.Label(
            card,
            text="College Mini-Project | Local-First Intelligence with Long-Term Memory, Document RAG & Strict Security",
            bg=theme.BG_SURFACE,
            fg=theme.ACCENT_PURPLE_LIGHT,
            font=theme.FONT_BODY,
        ).pack(anchor="w", pady=(4, 14))

        info_text = (
            "Included Scope (9 Desktop Features):\n"
            "  1. Local AI Chat (Ollama streaming + offline fallback)\n"
            "  2. Long-Term Memory (persistent user facts & relevance retrieval)\n"
            "  3. Memory Management (search, add, edit, forget, export/import, clear, save session)\n"
            "  4. Document RAG (deterministic blake2b embeddings + SQLite vector store)\n"
            "  5. Basic Task Planning (TaskPlanner + AgentExecutor loop)\n"
            "  6. Basic Tool Execution (Calculator, System Info, Time, App Launcher, File Tools)\n"
            "  7. Offline Functionality (InternetManager state machine & simulated killswitch)\n"
            "  8. Desktop GUI (Dark purple-blue sidebar workspace)\n"
            "  9. Security & Permissions (strict_tokens=True, single-use secrets tokens, path checks, durable JSONL audit)\n\n"
            f"Runtime Environment:\n"
            f"  Python: {platform.python_version()} ({sys.executable})\n"
            f"  Tkinter: {tk.TkVersion}\n"
            f"  Data Directory: {DATA_DIR}\n"
            f"  Database: {DB_PATH}\n"
            f"  Tool Audit Log: {self.orchestrator.tool_mgr.audit_log_path}"
        )
        tk.Label(card, text=info_text, bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_BODY, justify="left", anchor="nw").pack(
            fill="both", expand=True
        )

    # ------------------------------------------------------------------
    # Top Toggles, Sync, Modals & Background Status Poller
    # ------------------------------------------------------------------
    def _on_toggle_web_clicked(self) -> None:
        new_val = not bool(self.web_enabled_var.get())
        self.web_enabled_var.set(new_val)
        self.orchestrator.set_web_search_enabled(new_val)
        self._update_status_badges()

    def _on_toggle_offline_clicked(self) -> None:
        new_sim = not self.monitor.is_simulated_offline()
        self.monitor.set_simulated_offline(new_sim)
        self.sim_offline_var.set(new_sim)
        self._update_status_badges()

    def _on_sync_clicked(self) -> None:
        if not self.monitor.is_online():
            messagebox.showwarning("Offline", "Cannot synchronize while network is offline.", parent=self)
            return

        def worker() -> None:
            results = self.sync_engine.sync_all()
            if not results:
                self.after(0, lambda: messagebox.showwarning("No Sources", "No trusted sources configured.", parent=self))
                return
            failed = [r for r in results if r.status == "FAILED"]
            total_up = sum(r.facts_updated for r in results)
            total_add = sum(r.facts_added for r in results)
            if failed:
                summary = f"Sync completed with warnings.\nUpdated: {total_up}, Added: {total_add}, Failed: {len(failed)}"
                self.after(0, lambda s=summary: messagebox.showwarning("Sync Warning", s, parent=self))
            else:
                summary = f"Sync succeeded!\nUpdated: {total_up}, Added: {total_add}"
                self.after(0, lambda s=summary: messagebox.showinfo("Sync Success", s, parent=self))
            self.after(0, self._update_status_badges)

        threading.Thread(target=worker, daemon=True).start()

    def _show_history_window(self) -> None:
        HistoryModal(self, self.ke)

    def _show_review_window(self) -> None:
        ReviewQueueModal(self, self.ke, on_updated=self._update_status_badges)

    def _show_add_fact_window(self) -> None:
        def _on_saved(entity: str, attr: str, val: str, details: str) -> None:
            self._update_status_badges()
            self._append_assistant_message(f"✅ Fact saved: **{entity}** {attr} = **{val}** ({details})", provenance="Knowledge Base")

        AddFactModal(self, self.ke, on_saved=_on_saved)

    def _show_import_window(self) -> None:
        def _on_imported(count: int, filename: str) -> None:
            self._update_status_badges()
            self._append_assistant_message(f"📥 Imported **{count}** verified facts from `{filename}`.", provenance="Knowledge Base")

        ImportKnowledgeModal(self, self.ke, seed_path=SEED_DATA_PATH, on_imported=_on_imported)

    def _show_memory_window(self) -> None:
        self.show_view("memory")

    def _show_documents_window(self) -> None:
        self.show_view("documents")

    def _start_status_poller(self) -> None:
        def poll() -> None:
            while not self._poller_stop.is_set():
                try:
                    is_online = self.monitor.is_online()
                    is_sim = self.monitor.is_simulated_offline()
                    ollama_ok = self.llm.is_ollama_available()
                    doc_count = len(self.orchestrator.vector_store.list_documents())
                    web_on = bool(self.web_enabled_var.get())
                    self._safe_after(
                        lambda on=is_online, sim=is_sim, llm_ok=ollama_ok, docs=doc_count, web=web_on: self._apply_status_updates(
                            on, sim, llm_ok, docs, web
                        )
                    )
                except Exception:
                    pass
                self._poller_stop.wait(3.0)

        threading.Thread(target=poll, daemon=True, name="GUIStatusPoller").start()

    def _update_status_badges(self) -> None:
        def worker() -> None:
            try:
                is_online = self.monitor.is_online()
                is_sim = self.monitor.is_simulated_offline()
                ollama_ok = self.llm.is_ollama_available()
                doc_count = len(self.orchestrator.vector_store.list_documents())
                web_on = bool(self.web_enabled_var.get())
                self._safe_after(
                    lambda on=is_online, sim=is_sim, llm_ok=ollama_ok, docs=doc_count, web=web_on: self._apply_status_updates(
                        on, sim, llm_ok, docs, web
                    )
                )
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_status_updates(self, is_online: bool, is_sim: bool, ollama_ok: bool, doc_count: int, web_on: bool) -> None:
        try:
            self.sim_offline_var.set(is_sim)
            if is_online:
                self.net_badge.configure(text="● ONLINE", bg=theme.SUCCESS, fg="#ffffff")
                self.sidebar_status_lbl.configure(text="● Online Mode Ready", fg=theme.SUCCESS)
            elif is_sim:
                self.net_badge.configure(text="● SIM OFFLINE", bg=theme.DANGER, fg="#ffffff")
                self.sidebar_status_lbl.configure(text="● Simulated Offline", fg=theme.WARNING)
            else:
                self.net_badge.configure(text="● OFFLINE", bg=theme.DANGER, fg="#ffffff")
                self.sidebar_status_lbl.configure(text="● Offline Mode Ready", fg=theme.ACCENT_BLUE_LIGHT)

            if is_sim:
                self.btn_toggle_offline.configure(text="🌐 Go Online", bg=theme.DANGER)
            else:
                self.btn_toggle_offline.configure(text="🔒 Force Offline", bg=theme.BG_SURFACE_ALT)

            if ollama_ok:
                self.engine_badge.configure(text=f"⚡ {self.llm.model}", bg=theme.BG_SURFACE_ALT, fg=theme.ACCENT_BLUE_LIGHT)
            else:
                self.engine_badge.configure(text="🔍 Extractive Fallback", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_MUTED)

            if web_on and is_online:
                self.web_badge.configure(text="🌐 Web: ON", bg=theme.SUCCESS, fg="#ffffff")
                self.btn_web_toggle.configure(text="🌐 Web: ON", bg=theme.ACCENT_BLUE)
            elif web_on and not is_online:
                self.web_badge.configure(text="🌐 Web: OFFLINE", bg=theme.BG_SURFACE_ALT, fg=theme.WARNING)
                self.btn_web_toggle.configure(text="🌐 Web: ON", bg=theme.BG_SURFACE_ALT)
            else:
                self.web_badge.configure(text="🌐 Web: OFF", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_MUTED)
                self.btn_web_toggle.configure(text="🌐 Web: OFF", bg=theme.BG_SURFACE_ALT)

            self.docs_badge.configure(text=f"📄 {doc_count} Docs")
        except Exception:
            pass


def main() -> None:
    print("\n" + "=" * 65, flush=True)
    print("        OfflineMind - Modern Offline Desktop AI Assistant", flush=True)
    print("=" * 65, flush=True)
    print("  [*] Initializing local models, vector DB, and GUI...", flush=True)
    app = OfflineMindGUI()
    try:
        app.lift()
        app.focus_force()
    except Exception:
        pass

    print("  [+] GUI window is now active on your desktop.", flush=True)
    print("  [*] Close the application window or press Ctrl+C to exit.", flush=True)
    print("=" * 65 + "\n", flush=True)

    try:
        app.mainloop()
    except KeyboardInterrupt:
        print("\n[*] Exiting OfflineMind.", flush=True)
        app._on_close()
    finally:
        print("[*] OfflineMind GUI closed cleanly.", flush=True)


if __name__ == "__main__":
    main()
