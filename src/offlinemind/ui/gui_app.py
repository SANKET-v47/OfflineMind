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
        self.memory_enabled_var = tk.BooleanVar(value=bool(getattr(self.orchestrator.memory_mgr, "is_enabled", True)))
        self._stop_stream_event = threading.Event()
        self._poller_stop = threading.Event()
        self._attached_doc_path: Optional[str] = None
        self._last_assistant_reply: str = ""
        self._stream_start_index: Optional[str] = None
        self._stream_chunks: list[str] = []
        self._thinking_placeholder_active: bool = False
        self._is_streaming: bool = False
        self._current_plan: Optional[TaskPlan] = None
        self._active_view_key: str = "chat"
        self._nav_buttons: Dict[str, tk.Button] = {}
        self._views: Dict[str, tk.Frame] = {}

        theme.configure_ttk_styles(self)
        self._build_layout()
        self.show_view("chat")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_status_poller()
        self._update_status_badges()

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
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                cursor="hand2",
                font=("Segoe UI", 10, "bold"),
                anchor="w",
                padx=14,
                pady=9,
            )
            btn.bind("<Enter>", lambda _e, k=key, b=btn: b.configure(bg=theme.BG_NAV_HOVER) if self._active_view_key != k else None)
            btn.bind("<Leave>", lambda _e, k=key, b=btn: b.configure(bg=theme.BG_NAV_ACTIVE if self._active_view_key == k else theme.BG_SIDEBAR))
            btn.pack(fill="x", pady=2)
            self._nav_buttons[key] = btn

        # Sidebar bottom live status pill
        sidebar_footer = tk.Frame(sidebar, bg=theme.BG_SIDEBAR, padx=12, pady=12)
        sidebar_footer.pack(side="bottom", fill="x")
        self.sidebar_status_lbl = tk.Label(
            sidebar_footer,
            text="● Checking Mode...",
            bg=theme.SUCCESS_DARK,
            fg=theme.SUCCESS,
            font=theme.FONT_BADGE,
            padx=10,
            pady=7,
            highlightbackground=theme.SUCCESS,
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

        self.docs_badge = theme.make_badge(pills, text="📄 0 Docs", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY)
        self.docs_badge.pack(side="left", padx=4)

        self.engine_badge = theme.make_badge(pills, text="⚡ Checking LLM", bg=theme.BG_SURFACE_ALT, fg=theme.ACCENT_BLUE_LIGHT)
        self.engine_badge.pack(side="left", padx=4)

        self.net_badge = theme.make_badge(pills, text="● CHECKING", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY)
        self.net_badge.pack(side="left", padx=4)

        self.btn_web_toggle = theme.make_button(
            pills, "● Web: ON", self._on_toggle_web_clicked, bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, hover_bg="#143D2B", padx=11, pady=4, font=theme.FONT_BADGE, border=theme.SUCCESS
        )
        self.btn_web_toggle.pack(side="left", padx=(6, 4))

        self.btn_toggle_offline = theme.make_button(
            pills, "🔒 Force Offline", self._on_toggle_offline_clicked, bg=theme.BG_SURFACE_ALT, padx=10, pady=4, font=theme.FONT_BADGE, border=theme.BORDER_GLASS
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

        # Welcome Banner + 4 Centered Feature Shortcut Cards (auto-compacts once chat begins)
        hero = theme.make_glass_card(view, bg=theme.BG_SURFACE, border=theme.BORDER_GLOW, padx=16, pady=12, glow=theme.BORDER_GLOW_SOFT)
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
        theme.make_button(action_strip, "🗑️ New Chat", self._on_new_chat_clicked, bg=theme.BG_SURFACE_ALT, pady=4, border=theme.BORDER_GLASS).pack(side="left", padx=4)
        theme.make_button(action_strip, "📋 Copy Last", self._copy_last_reply, bg=theme.BG_SURFACE_ALT, pady=4, border=theme.BORDER_GLASS).pack(side="left", padx=4)

        tk.Label(
            hero,
            text="Your private AI assistant. Ask questions, explore documents, remember important information, and organize tasks.",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_SECONDARY,
            font=theme.FONT_SMALL,
        ).pack(anchor="w", pady=(2, 0))

        self.chat_cards_row = tk.Frame(hero, bg=theme.BG_SURFACE)
        self.chat_cards_row.pack(fill="x", pady=(10, 0))
        quick_cards = [
            ("🧠", "Ask Anything", "Chat with your AI assistant", lambda: self.entry_query.focus_set()),
            ("📚", "Remember", "Save & recall key info", lambda: self._prefill_chat("Remember that ")),
            ("📄", "Use Documents", "Upload & query files (RAG)", self._on_attach_clicked),
            ("⚡", "Plan & Do", "Create & run task plans", lambda: self.show_view("planner")),
        ]
        for idx, (cicon, ctitle, cdesc, cb) in enumerate(quick_cards):
            card_btn = tk.Button(
                self.chat_cards_row,
                text=f"{cicon}\n{ctitle}\n{cdesc}",
                command=cb,
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_PRIMARY,
                activebackground="#242748",
                activeforeground="#FFFFFF",
                relief="flat",
                bd=0,
                highlightbackground=theme.BORDER_GLASS,
                highlightthickness=1,
                cursor="hand2",
                font=("Segoe UI", 9, "bold"),
                justify="center",
                anchor="center",
                padx=10,
                pady=9,
            )
            card_btn.bind("<Enter>", lambda _e, b=card_btn: b.configure(bg="#242748", highlightbackground=theme.BORDER_GLOW))
            card_btn.bind("<Leave>", lambda _e, b=card_btn: b.configure(bg=theme.BG_SURFACE_ALT, highlightbackground=theme.BORDER_GLASS))
            card_btn.pack(side="left", fill="x", expand=True, padx=(0 if idx == 0 else 8, 0))

        # Chat Transcript Card
        chat_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, padx=12, pady=10)
        chat_card.pack(fill="both", expand=True, pady=(0, 10))

        self.chat_display = scrolledtext.ScrolledText(
            chat_card,
            wrap="word",
            height=10,
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY,
            insertbackground=theme.TEXT_PRIMARY,
            relief="flat",
            bd=0,
            padx=12,
            pady=8,
        )
        self.chat_display.pack(fill="both", expand=True)
        self.chat_display.config(state="disabled")

        self.chat_display.tag_config("user_header", foreground=theme.ACCENT_PURPLE_LIGHT, font=("Segoe UI", 9, "bold"), justify="right", rmargin=14, spacing1=8)
        self.chat_display.tag_config(
            "user_body",
            foreground="#FFFFFF",
            background="#5B21B6",
            font=theme.FONT_BODY,
            justify="right",
            lmargin1=140,
            lmargin2=140,
            rmargin=14,
            spacing1=6,
            spacing3=6,
        )
        self.chat_display.tag_config("ai_header", foreground=theme.ACCENT_PURPLE_LIGHT, font=("Segoe UI", 10, "bold"), spacing1=8)
        self.chat_display.tag_config("ai_body", foreground=theme.TEXT_PRIMARY, font=theme.FONT_BODY, spacing2=2)
        self.chat_display.tag_config("md_h1", foreground="#FFFFFF", font=("Segoe UI", 13, "bold"), spacing1=6, spacing3=3)
        self.chat_display.tag_config("md_h2", foreground=theme.ACCENT_PURPLE_LIGHT, font=("Segoe UI", 11, "bold"), spacing1=5, spacing3=2)
        self.chat_display.tag_config("md_h3", foreground=theme.ACCENT_BLUE_LIGHT, font=("Segoe UI", 10, "bold"), spacing1=4, spacing3=2)
        self.chat_display.tag_config("md_bold", foreground="#FFFFFF", font=("Segoe UI", 10, "bold"))
        self.chat_display.tag_config("md_italic", foreground=theme.TEXT_SECONDARY, font=("Segoe UI", 10, "italic"))
        self.chat_display.tag_config("md_bold_italic", foreground="#FFFFFF", font=("Segoe UI", 10, "bold italic"))
        self.chat_display.tag_config("md_code", foreground="#C4B5FD", background=theme.BG_SURFACE_ALT, font=theme.FONT_MONO)
        self.chat_display.tag_config(
            "md_code_block",
            foreground="#E2E8F0",
            background=theme.BG_APP,
            font=theme.FONT_MONO,
            lmargin1=14,
            lmargin2=14,
            rmargin=14,
            spacing1=3,
            spacing3=3,
        )
        self.chat_display.tag_config("code_kw", foreground="#C084FC", background=theme.BG_APP, font=("Consolas", 9, "bold"))
        self.chat_display.tag_config("code_str", foreground="#86EFAC", background=theme.BG_APP, font=theme.FONT_MONO)
        self.chat_display.tag_config("code_num", foreground="#FDBA74", background=theme.BG_APP, font=theme.FONT_MONO)
        self.chat_display.tag_config("code_comment", foreground="#64748B", background=theme.BG_APP, font=("Consolas", 9, "italic"))
        self.chat_display.tag_config("md_bullet", foreground=theme.TEXT_PRIMARY, font=theme.FONT_BODY, lmargin1=14, lmargin2=26, spacing2=2)
        self.chat_display.tag_config("md_subbullet", foreground=theme.TEXT_PRIMARY, font=theme.FONT_BODY, lmargin1=28, lmargin2=40, spacing2=2)
        self.chat_display.tag_config("md_quote", foreground=theme.TEXT_SECONDARY, font=("Segoe UI", 10, "italic"), lmargin1=14, lmargin2=14, spacing2=2)
        self.chat_display.tag_config("md_hr", foreground=theme.BORDER_GLASS, font=theme.FONT_SMALL)
        self.chat_display.tag_config("provenance", foreground=theme.TEXT_MUTED, font=("Segoe UI", 8, "italic"))

        # Prominent Neon-Rimmed Input Bar Card
        input_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, border=theme.BORDER_GLOW, padx=12, pady=10, glow=theme.BORDER_GLOW_SOFT)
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

        self.btn_send = theme.make_button(row, "Send ➤", self._on_send_clicked, bg=theme.ACCENT_PURPLE, padx=16, pady=6, font=("Segoe UI", 10, "bold"))
        self.btn_send.pack(side="right")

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
        if hasattr(self, "chat_cards_row") and not self.chat_cards_row.winfo_ismapped():
            self.chat_cards_row.pack(fill="x", pady=(10, 0))
        self._append_assistant_message("Started a fresh conversation. Short-term context cleared.", provenance="New Session")

    def _on_stop_clicked(self) -> None:
        self._stop_stream_event.set()
        self.btn_stop.config(state="disabled")

    def _on_send_clicked(self) -> None:
        query = self.entry_query.get().strip()
        if not query:
            return

        if hasattr(self, "chat_cards_row") and self.chat_cards_row.winfo_manager():
            self.chat_cards_row.pack_forget()

        attached_doc = self._attached_doc_path
        self._clear_attachment()
        self.entry_query.delete(0, tk.END)

        display_q = f"{query}  [Attached: {Path(attached_doc).name}]" if attached_doc else query
        self._append_user_message(display_q)
        self._is_streaming = True
        self.btn_stop.config(state="normal")
        self.btn_send.config(state="disabled")
        self._stop_stream_event.clear()

        def worker() -> None:
            self._safe_after(self._prepare_assistant_bubble)
            if attached_doc and Path(attached_doc).is_file():
                try:
                    self.orchestrator.vector_store.add_document(Path(attached_doc))
                except Exception as exc:
                    self._safe_after(lambda err=exc: self._append_stream_chunk(f"\n[Attachment ingestion warning: {err}]\n"))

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
            self._safe_after(self._set_streaming_idle)
            self._safe_after(self._update_status_badges)

        threading.Thread(target=worker, daemon=True).start()

    def _set_streaming_idle(self) -> None:
        self._is_streaming = False
        self.btn_stop.config(state="disabled")
        self.btn_send.config(state="normal")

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
        self.chat_display.insert(tk.END, "Thinking...", "provenance")
        self._thinking_placeholder_active = True
        self._thinking_dot_step = 0
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")
        self._schedule_thinking_animation()

    def _schedule_thinking_animation(self) -> None:
        if self._poller_stop.is_set() or not self._thinking_placeholder_active:
            return
        try:
            self.after(350, self._animate_thinking_dots)
        except Exception:
            pass

    def _animate_thinking_dots(self) -> None:
        if self._poller_stop.is_set() or not self._thinking_placeholder_active or not self._stream_start_index:
            return
        dots = (".", "..", "...")[self._thinking_dot_step % 3]
        self._thinking_dot_step += 1
        try:
            self.chat_display.config(state="normal")
            self.chat_display.delete(self._stream_start_index, "end-1c")
            self.chat_display.insert(tk.END, f"Thinking{dots}", "provenance")
            self.chat_display.config(state="disabled")
            self._schedule_thinking_animation()
        except Exception:
            pass

    def _append_stream_chunk(self, chunk: str) -> None:
        self.chat_display.config(state="normal")
        if self._thinking_placeholder_active and self._stream_start_index:
            try:
                self.chat_display.delete(self._stream_start_index, "end-1c")
            except Exception:
                pass
            self._thinking_placeholder_active = False
        self._stream_chunks.append(chunk)
        self.chat_display.insert(tk.END, chunk, "ai_body")
        self.chat_display.see(tk.END)
        self.chat_display.config(state="disabled")

    def _insert_inline_markdown(self, line: str, base_tag: str = "ai_body") -> None:
        """Inserts a single line into chat_display, rendering bold, italic, and inline code cleanly."""
        import re as _re

        # Render markdown links `[label](url)` cleanly without noisy raw brackets
        clean_line = _re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", line)
        pattern = _re.compile(
            r"(\*\*\*[^*\n]+?\*\*\*|___[^_\n]+?___|\*\*[^*\n]+?\*\*|__[^_\n]+?__|`[^`\n]+?`|\*(?!\s)[^*\n]+?(?<!\s)\*|_(?!\s)[^_\n]+?(?<!\s)_)"
        )
        pos = 0
        for match in pattern.finditer(clean_line):
            if match.start() > pos:
                self.chat_display.insert(tk.END, clean_line[pos:match.start()], (base_tag,))
            token = match.group(0)
            if (token.startswith("***") and token.endswith("***")) or (token.startswith("___") and token.endswith("___")):
                self.chat_display.insert(tk.END, token[3:-3], (base_tag, "md_bold_italic"))
            elif (token.startswith("**") and token.endswith("**")) or (token.startswith("__") and token.endswith("__")):
                self.chat_display.insert(tk.END, token[2:-2], (base_tag, "md_bold"))
            elif token.startswith("`") and token.endswith("`"):
                self.chat_display.insert(tk.END, f" {token[1:-1]} ", (base_tag, "md_code"))
            elif (token.startswith("*") and token.endswith("*")) or (token.startswith("_") and token.endswith("_")):
                self.chat_display.insert(tk.END, token[1:-1], (base_tag, "md_italic"))
            pos = match.end()
        if pos < len(clean_line):
            self.chat_display.insert(tk.END, clean_line[pos:], (base_tag,))

    def _insert_markdown_text(self, text: str) -> None:
        """Formats headings, lists, blockquotes, inline emphasis, and code blocks cleanly without raw markdown clutter."""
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
                self._insert_code_line_highlighted(raw_line)
                continue

            if _re.match(r"^(?:-{3,}|\*{3,}|_{3,})$", stripped):
                self.chat_display.insert(tk.END, "────────────────────────────────\n", "md_hr")
                continue

            h_match = _re.match(r"^(#{1,4})\s+(.+)$", stripped)
            if h_match:
                level = len(h_match.group(1))
                tag = "md_h1" if level == 1 else ("md_h2" if level == 2 else "md_h3")
                heading_text = _re.sub(r"(\*\*|__|`)([^`*_]+?)\1", r"\2", h_match.group(2)).strip()
                self.chat_display.insert(tk.END, f"{heading_text}\n", tag)
                continue

            quote_match = _re.match(r"^>\s*(.+)$", stripped)
            if quote_match:
                self.chat_display.insert(tk.END, "│ ", ("md_quote",))
                self._insert_inline_markdown(quote_match.group(1), base_tag="md_quote")
                self.chat_display.insert(tk.END, "\n", ("md_quote",))
                continue

            bullet_match = _re.match(r"^([ \t]*)[-*•+]\s+(.+)$", raw_line)
            if bullet_match:
                indent_len = len(bullet_match.group(1).replace("\t", "    "))
                is_sub = indent_len >= 2
                bullet_tag = "md_subbullet" if is_sub else "md_bullet"
                marker = "      ◦  " if is_sub else "  •  "
                self.chat_display.insert(tk.END, marker, (bullet_tag,))
                self._insert_inline_markdown(bullet_match.group(2), base_tag=bullet_tag)
                self.chat_display.insert(tk.END, "\n", (bullet_tag,))
                continue

            num_match = _re.match(r"^([ \t]*)(\d+\.)\s+(.+)$", raw_line)
            if num_match:
                indent_len = len(num_match.group(1).replace("\t", "    "))
                bullet_tag = "md_subbullet" if indent_len >= 2 else "md_bullet"
                prefix = "    " if indent_len >= 2 else "  "
                self.chat_display.insert(tk.END, f"{prefix}{num_match.group(2)} ", (bullet_tag, "md_bold"))
                self._insert_inline_markdown(num_match.group(3), base_tag=bullet_tag)
                self.chat_display.insert(tk.END, "\n", (bullet_tag,))
                continue

            self._insert_inline_markdown(raw_line, base_tag="ai_body")
            if idx < len(lines) - 1:
                self.chat_display.insert(tk.END, "\n", "ai_body")

    def _insert_code_line_highlighted(self, raw_line: str) -> None:
        """Applies lightweight syntax highlighting inside fenced code blocks."""
        import re as _re

        token_re = _re.compile(
            r"(#[^\n]*|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\b(?:def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|yield|in|and|or|not|True|False|None|int|str|float|bool|list|dict|void|const|let|var|function|include|public|private|struct)\b|\b\d+(?:\.\d+)?\b)"
        )
        pos = 0
        for m in token_re.finditer(raw_line):
            if m.start() > pos:
                self.chat_display.insert(tk.END, raw_line[pos:m.start()], "md_code_block")
            tok = m.group(0)
            if tok.startswith("#") or tok.startswith("//"):
                tag = ("md_code_block", "code_comment")
            elif tok.startswith("\"") or tok.startswith("'"):
                tag = ("md_code_block", "code_str")
            elif tok[0].isdigit():
                tag = ("md_code_block", "code_num")
            else:
                tag = ("md_code_block", "code_kw")
            self.chat_display.insert(tk.END, tok, tag)
            pos = m.end()
        if pos < len(raw_line):
            self.chat_display.insert(tk.END, raw_line[pos:], "md_code_block")
        self.chat_display.insert(tk.END, "\n", "md_code_block")

    def _copy_message_text(self, text: str) -> None:
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)

    def _embed_message_copy_action(self, msg_text: str) -> None:
        if not msg_text.strip():
            return
        bar = tk.Frame(self.chat_display, bg=theme.BG_SURFACE)
        theme.make_button(
            bar,
            "📋 Copy",
            lambda t=msg_text: self._copy_message_text(t),
            bg=theme.BG_SURFACE_ALT,
            fg=theme.TEXT_SECONDARY,
            padx=8,
            pady=2,
            font=theme.FONT_BADGE,
            border=theme.BORDER_GLASS,
        ).pack(side="left", pady=(2, 4))
        self.chat_display.window_create(tk.END, window=bar)
        self.chat_display.insert(tk.END, "\n")

    def _finish_assistant_stream(self, provenance: Optional[str] = None) -> None:
        self.chat_display.config(state="normal")
        if self._thinking_placeholder_active and self._stream_start_index and not self._stream_chunks:
            try:
                self.chat_display.delete(self._stream_start_index, "end-1c")
            except Exception:
                pass
        self._thinking_placeholder_active = False
        full_text = ""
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
        if full_text:
            self._embed_message_copy_action(full_text)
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
        top_bar.pack(fill="x", pady=(0, 8))

        self.mem_search_entry = theme.make_input(top_bar)
        self.mem_search_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.mem_search_entry.bind("<KeyRelease>", lambda _e: self._refresh_memory_view())

        theme.make_button(top_bar, "+ Add Memory", self._add_memory_dialog, bg=theme.ACCENT_PURPLE).pack(side="left", padx=4)
        theme.make_button(top_bar, "✏️ Edit", self._edit_selected_memory, bg=theme.ACCENT_BLUE).pack(side="left", padx=4)
        theme.make_button(top_bar, "🗑️ Forget", self._forget_selected_memory, bg=theme.DANGER, hover_bg="#DC2626").pack(side="left", padx=4)
        theme.make_button(top_bar, "🔄 Refresh", lambda: self._refresh_memory_view(status_msg="Memory list refreshed."), bg=theme.BG_SURFACE_ALT).pack(
            side="left", padx=4
        )

        self.mem_status_lbl = tk.Label(view, text="", bg=theme.BG_APP, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, anchor="w")
        self.mem_status_lbl.pack(fill="x", pady=(0, 6))

        cards_container = theme.make_glass_card(view, bg=theme.BG_SURFACE, padx=10, pady=10)
        cards_container.pack(fill="both", expand=True, pady=(0, 10))
        mem_outer, _mem_canvas, self.mem_cards_inner = theme.make_scrollable_frame(cards_container, bg=theme.BG_SURFACE)
        mem_outer.pack(fill="both", expand=True)

        self._selected_memory_key: Optional[str] = None
        self._memory_cards: Dict[str, tk.Frame] = {}
        self._memory_rows: list[tuple[str, str]] = []

        actions_card = theme.make_glass_card(view, padx=14, pady=10)
        actions_card.pack(fill="x")
        theme.make_button(actions_card, "📤 Export JSON", self._export_memory_action, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=(0, 6))
        theme.make_button(actions_card, "📥 Import JSON", self._import_memory_action, bg=theme.BG_SURFACE_ALT).pack(side="left", padx=6)
        theme.make_button(actions_card, "💾 Save Chat Session", self._save_chat_session_action, bg=theme.ACCENT_BLUE).pack(side="left", padx=6)
        theme.make_button(actions_card, "🧹 Clear All Memory", self._clear_all_memory_action, bg=theme.DANGER, hover_bg="#DC2626").pack(
            side="right"
        )
        self.mem_sessions_lbl = tk.Label(actions_card, text="Saved Sessions: 0", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL)
        self.mem_sessions_lbl.pack(side="right", padx=12)

    @staticmethod
    def _infer_memory_category(key: str, val: str) -> str:
        from offlinemind.memory.memory_manager import MemoryManager

        imp, _sk, _sv = MemoryManager.classify_statement(str(val))
        k_low = key.lower()
        if imp.value in ("important", "long_term") or any(w in k_low for w in ("name", "college", "role", "location", "user")):
            return "Profile / Identity"
        if imp.value == "useful" or "favorite" in k_low or "prefer" in k_low:
            return "Preference"
        return "Saved Fact"

    def _select_memory_card(self, key: str) -> None:
        self._selected_memory_key = key
        for k, card in self._memory_cards.items():
            try:
                card.configure(highlightbackground=theme.ACCENT_PURPLE if k == key else theme.BORDER_GLASS)
            except Exception:
                pass

    def _refresh_memory_view(self, status_msg: Optional[str] = None) -> None:
        for child in self.mem_cards_inner.winfo_children():
            child.destroy()
        self._memory_cards.clear()
        self._memory_rows.clear()

        needle = self.mem_search_entry.get().strip().lower()
        facts = self.orchestrator.memory_mgr.get_all_facts()

        updated_str = ""
        try:
            pfile = getattr(self.orchestrator.memory_mgr, "profile_file", None)
            if pfile and Path(pfile).exists():
                from datetime import datetime
                ts = datetime.fromtimestamp(Path(pfile).stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                updated_str = f"Updated {ts}"
        except Exception:
            updated_str = ""

        shown = 0
        for k, v in facts.items():
            if needle and needle not in str(k).lower() and needle not in str(v).lower():
                continue
            shown += 1
            self._memory_rows.append((str(k), str(v)))
            is_sel = self._selected_memory_key == k
            card = theme.make_glass_card(
                self.mem_cards_inner,
                bg=theme.BG_SURFACE_ALT,
                border=theme.ACCENT_PURPLE if is_sel else theme.BORDER_GLASS,
                padx=14,
                pady=10,
            )
            card.pack(fill="x", pady=(0, 8), padx=2)
            self._memory_cards[str(k)] = card

            left = tk.Frame(card, bg=theme.BG_SURFACE_ALT)
            left.pack(side="left", fill="both", expand=True)

            meta_row = tk.Frame(left, bg=theme.BG_SURFACE_ALT)
            meta_row.pack(fill="x", pady=(0, 4))
            cat = self._infer_memory_category(str(k), str(v))
            theme.make_badge(meta_row, cat, bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, padx=7, pady=2).pack(side="left")
            tk.Label(meta_row, text=f"  Key: {k}", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(side="left")
            if updated_str:
                tk.Label(meta_row, text=f"•  {updated_str}", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_MUTED, font=theme.FONT_SMALL).pack(side="left", padx=(6, 0))

            val_lbl = tk.Label(
                left,
                text=str(v),
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_PRIMARY,
                font=("Segoe UI", 10, "bold"),
                anchor="w",
                justify="left",
                wraplength=560,
            )
            val_lbl.pack(fill="x")

            right = tk.Frame(card, bg=theme.BG_SURFACE_ALT)
            right.pack(side="right", padx=(10, 0))
            theme.make_button(right, "✏️ Edit", lambda key=k: self._edit_memory_key(key), bg=theme.BG_SURFACE, padx=10, pady=4).pack(
                side="left", padx=(0, 6)
            )
            theme.make_button(
                right, "🗑️", lambda key=k: self._forget_memory_key(key), bg=theme.DANGER_DARK, fg=theme.DANGER, hover_bg="#541B22", padx=9, pady=4
            ).pack(side="left")

            for w in (card, left, meta_row, val_lbl):
                w.bind("<Button-1>", lambda _e, key=k: self._select_memory_card(key))

        if shown == 0:
            empty_msg = "No saved memories match your filter." if needle else "No memories saved yet. Click '+ Add Memory' or tell OfflineMind 'Remember that ...'."
            tk.Label(
                self.mem_cards_inner,
                text=empty_msg,
                bg=theme.BG_SURFACE,
                fg=theme.TEXT_SECONDARY,
                font=theme.FONT_BODY,
                pady=28,
            ).pack(fill="x")

        sessions = self.orchestrator.memory_mgr.list_saved_sessions()
        self.mem_sessions_lbl.configure(text=f"Saved Sessions: {len(sessions)}")
        if status_msg:
            self.mem_status_lbl.configure(text=status_msg, fg=theme.SUCCESS)
        else:
            self.mem_status_lbl.configure(text=f"Showing {shown} of {len(facts)} saved memory entries.", fg=theme.TEXT_SECONDARY)

    def _add_memory_dialog(self) -> None:
        key = simpledialog.askstring("Add Memory", "Memory key (e.g. user_name, favorite_language):", parent=self)
        if not key or not key.strip():
            return
        val = simpledialog.askstring("Add Memory", f"Value for '{key.strip()}':", parent=self)
        if val is None or not val.strip():
            return
        ok = self.orchestrator.memory_mgr.remember_fact(key.strip(), val.strip())
        if ok:
            self._selected_memory_key = key.strip()
            self._refresh_memory_view(status_msg=f"Saved memory '{key.strip()}'.")
        else:
            self.mem_status_lbl.configure(text=f"Failed to save memory '{key.strip()}'.", fg=theme.DANGER)

    def _edit_memory_key(self, key: str) -> None:
        self._select_memory_card(key)
        facts = self.orchestrator.memory_mgr.get_all_facts()
        old_val = facts.get(key, "")
        new_val = simpledialog.askstring("Edit Memory", f"Update value for '{key}':", initialvalue=str(old_val), parent=self)
        if new_val is not None and new_val.strip():
            ok = self.orchestrator.memory_mgr.remember_fact(str(key), new_val.strip())
            if ok:
                self._refresh_memory_view(status_msg=f"Updated memory '{key}'.")
            else:
                self.mem_status_lbl.configure(text=f"Failed to update memory '{key}'.", fg=theme.DANGER)

    def _edit_selected_memory(self) -> None:
        if not self._selected_memory_key or self._selected_memory_key not in self.orchestrator.memory_mgr.get_all_facts():
            messagebox.showinfo("Select Memory", "Click a memory card first to edit.", parent=self)
            return
        self._edit_memory_key(self._selected_memory_key)

    def _forget_memory_key(self, key: str) -> None:
        if not messagebox.askyesno("Confirm Delete", f"Permanently remove memory '{key}'?", parent=self):
            return
        removed = self.orchestrator.memory_mgr.forget_fact(key)
        if self._selected_memory_key == key:
            self._selected_memory_key = None
        if removed:
            self._refresh_memory_view(status_msg=f"Removed memory '{key}'.")
        else:
            self._refresh_memory_view(status_msg=f"Memory '{key}' was not found.")

    def _forget_selected_memory(self) -> None:
        if not self._selected_memory_key or self._selected_memory_key not in self.orchestrator.memory_mgr.get_all_facts():
            self.mem_status_lbl.configure(text="Click a memory card to select it for removal.", fg=theme.WARNING)
            return
        self._forget_memory_key(self._selected_memory_key)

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

        # Centered Dropzone Upload Card matching reference
        upload_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, border=theme.BORDER_GLOW, padx=18, pady=14, glow=theme.BORDER_GLOW_SOFT)
        upload_card.pack(fill="x", pady=(0, 8))

        up_inner = tk.Frame(upload_card, bg=theme.BG_SURFACE)
        up_inner.pack(fill="x")
        up_icon = tk.Label(up_inner, text="☁️", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=("Segoe UI", 18))
        up_icon.pack()
        up_title = tk.Label(
            up_inner,
            text="Drop or click to upload files for Offline RAG",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_CARD_TITLE,
        )
        up_title.pack(pady=(2, 1))
        up_sub = tk.Label(
            up_inner,
            text="Supports: .PDF, .TXT, .MD, .DOCX, .PY, .JSON, .CSV",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_SECONDARY,
            font=theme.FONT_SMALL,
        )
        up_sub.pack(pady=(0, 8))
        self.btn_upload_doc = theme.make_button(up_inner, "➕ Upload Document...", self._upload_document_action, bg=theme.ACCENT_PURPLE, padx=16, pady=6)
        self.btn_upload_doc.pack()
        for w in (upload_card, up_inner, up_icon, up_title, up_sub):
            w.bind("<Button-1>", lambda _e: self._upload_document_action())

        status_row = tk.Frame(view, bg=theme.BG_APP)
        status_row.pack(fill="x", pady=(0, 6))
        self.doc_count_hdr_lbl = tk.Label(
            status_row,
            text="Indexed Documents (0)",
            bg=theme.BG_APP,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_CARD_TITLE,
        )
        self.doc_count_hdr_lbl.pack(side="left", padx=(0, 12))
        self.doc_status_lbl = tk.Label(status_row, text="", bg=theme.BG_APP, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, anchor="w")
        self.doc_status_lbl.pack(side="left", fill="x", expand=True)
        self.doc_progress = ttk.Progressbar(status_row, mode="indeterminate", length=160, style="Purple.Horizontal.TProgressbar")

        # Indexed Document Cards Container
        list_card = theme.make_glass_card(view, bg=theme.BG_SURFACE, padx=10, pady=10)
        list_card.pack(fill="both", expand=True, pady=(0, 8))
        doc_outer, _doc_canvas, self.doc_cards_inner = theme.make_scrollable_frame(list_card, bg=theme.BG_SURFACE)
        doc_outer.pack(fill="both", expand=True)
        self._selected_doc_id: Optional[str] = None
        self._doc_cards: Dict[str, tk.Frame] = {}
        self._doc_rows: list[Dict[str, Any]] = []

        doc_actions = tk.Frame(view, bg=theme.BG_APP)
        doc_actions.pack(fill="x", pady=(0, 8))
        theme.make_button(doc_actions, "💬 Ask About Selected Document", self._ask_selected_doc_in_chat, bg=theme.ACCENT_BLUE).pack(side="left", padx=(0, 6))
        theme.make_button(doc_actions, "🗑️ Remove Selected", self._delete_selected_doc_action, bg=theme.DANGER_DARK, fg=theme.DANGER, hover_bg="#541B22").pack(
            side="left"
        )
        theme.make_button(doc_actions, "🔄 Refresh", self._refresh_documents_view, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS).pack(side="right")

        # Retrieval Tester
        search_card = theme.make_glass_card(view, padx=12, pady=8)
        search_card.pack(fill="x")
        top_s = tk.Frame(search_card, bg=theme.BG_SURFACE)
        top_s.pack(fill="x", pady=(0, 6))
        self.rag_query_entry = theme.make_input(top_s)
        self.rag_query_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.rag_query_entry.bind("<Return>", lambda _e: self._search_rag_chunks())
        theme.make_button(top_s, "🔍 Search Chunks", self._search_rag_chunks, bg=theme.ACCENT_BLUE).pack(side="right")

        self.rag_results_box = scrolledtext.ScrolledText(
            search_card, height=4, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, relief="flat", state="disabled"
        )
        self.rag_results_box.pack(fill="x")

    def _select_document_card(self, doc_id: str) -> None:
        self._selected_doc_id = doc_id
        for did, card in self._doc_cards.items():
            try:
                card.configure(highlightbackground=theme.BORDER_GLOW if did == doc_id else theme.BORDER_GLASS)
            except Exception:
                pass

    def _refresh_documents_view(self) -> None:
        for child in self.doc_cards_inner.winfo_children():
            child.destroy()
        self._doc_cards.clear()
        self._doc_rows.clear()

        docs = self.orchestrator.vector_store.list_documents()
        self._doc_rows = list(docs)
        self.doc_count_hdr_lbl.configure(text=f"Indexed Documents ({len(docs)})")

        ext_icons = {".pdf": "📕", ".docx": "📘", ".md": "📝", ".py": "🐍", ".json": "🗂️", ".csv": "📊"}
        for d in docs:
            did = d["doc_id"]
            is_sel = self._selected_doc_id == did
            card = theme.make_glass_card(
                self.doc_cards_inner,
                bg=theme.BG_SURFACE_ALT,
                border=theme.BORDER_GLOW if is_sel else theme.BORDER_GLASS,
                padx=12,
                pady=9,
            )
            card.pack(fill="x", pady=(0, 6), padx=2)
            self._doc_cards[did] = card

            left = tk.Frame(card, bg=theme.BG_SURFACE_ALT)
            left.pack(side="left", fill="both", expand=True)

            ext = str(d.get("extension", "") or "").lower()
            icon = ext_icons.get(ext, "📄")
            name_lbl = tk.Label(
                left,
                text=f"{icon}  {d['name']}",
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_PRIMARY,
                font=("Segoe UI", 10, "bold"),
                anchor="w",
            )
            name_lbl.pack(fill="x")

            meta_lbl = tk.Label(
                left,
                text=f"{ext.lstrip('.').upper() or 'FILE'}  •  {d.get('chunk_count', 0)} chunks  •  {d.get('char_count', 0):,} chars",
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_SECONDARY,
                font=theme.FONT_SMALL,
                anchor="w",
            )
            meta_lbl.pack(fill="x", pady=(2, 0))

            right = tk.Frame(card, bg=theme.BG_SURFACE_ALT)
            right.pack(side="right", padx=(8, 0))
            theme.make_badge(right, "✓ Indexed", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, border=theme.SUCCESS, padx=7, pady=2).pack(
                side="left", padx=(0, 6)
            )
            theme.make_button(
                right, "💬 Ask", lambda doc_id=did: (self._select_document_card(doc_id), self._ask_selected_doc_in_chat()), bg=theme.ACCENT_BLUE, padx=8, pady=3
            ).pack(side="left", padx=(0, 4))
            theme.make_button(
                right, "🗑️", lambda doc_id=did: (self._select_document_card(doc_id), self._delete_selected_doc_action()), bg=theme.DANGER_DARK, fg=theme.DANGER, hover_bg="#541B22", padx=8, pady=3
            ).pack(side="left")

            for w in (card, left, name_lbl, meta_lbl):
                w.bind("<Button-1>", lambda _e, doc_id=did: self._select_document_card(doc_id))

        if not docs:
            tk.Label(
                self.doc_cards_inner,
                text="No documents indexed yet. Upload a PDF, TXT, DOCX, MD, or CSV file above to search locally.",
                bg=theme.BG_SURFACE,
                fg=theme.TEXT_SECONDARY,
                font=theme.FONT_BODY,
                pady=26,
            ).pack(fill="x")

        if not self.doc_status_lbl.cget("text"):
            self.doc_status_lbl.configure(text="Ready for offline vector retrieval.", fg=theme.TEXT_SECONDARY)
        self._update_status_badges()

    def _ask_selected_doc_in_chat(self) -> None:
        if not self._selected_doc_id:
            self.doc_status_lbl.configure(text="Select a document card first to ask about it in Chat.", fg=theme.WARNING)
            return
        doc = next((d for d in self.orchestrator.vector_store.list_documents() if d["doc_id"] == self._selected_doc_id), None)
        if not doc:
            return
        doc_path = doc.get("path", "")
        if doc_path and Path(doc_path).is_file():
            self._attached_doc_path = doc_path
            self.attach_lbl.configure(text=f"📄 Attached: {doc['name']}")
            self.attach_bar.pack(fill="x", pady=(0, 6))
        self.show_view("chat")
        self.entry_query.focus_set()

    def _upload_document_action(self) -> None:
        f_path = filedialog.askopenfilename(
            parent=self,
            title="Select Document for Offline RAG",
            filetypes=[("Supported Files", "*.pdf;*.txt;*.docx;*.md;*.py;*.json;*.csv"), ("All Files", "*.*")],
        )
        if not f_path:
            return
        self.doc_status_lbl.configure(text=f"Indexing '{Path(f_path).name}'...", fg=theme.ACCENT_BLUE_LIGHT)
        self.btn_upload_doc.configure(state="disabled")
        self.doc_progress.pack(side="right", padx=(8, 0))
        self.doc_progress.start(12)

        def worker() -> None:
            try:
                doc_id = self.orchestrator.vector_store.add_document(Path(f_path))
                docs = self.orchestrator.vector_store.list_documents()
                match = next((d for d in docs if d["doc_id"] == doc_id), None)
                chunks_n = match.get("chunk_count", 0) if match else 0

                def _ok() -> None:
                    self.doc_progress.stop()
                    self.doc_progress.pack_forget()
                    self.btn_upload_doc.configure(state="normal")
                    self.doc_status_lbl.configure(text=f"✓ Indexed '{Path(f_path).name}' ({chunks_n} chunks).", fg=theme.SUCCESS)
                    self._refresh_documents_view()
                    messagebox.showinfo("Document Indexed", f"Ingested '{Path(f_path).name}' into RAG store.", parent=self)

                self._safe_after(_ok)
            except Exception as exc:
                def _fail(e: Exception = exc) -> None:
                    self.doc_progress.stop()
                    self.doc_progress.pack_forget()
                    self.btn_upload_doc.configure(state="normal")
                    self.doc_status_lbl.configure(text=f"✕ Indexing failed: {e}", fg=theme.DANGER)
                    messagebox.showerror("Ingestion Error", str(e), parent=self)

                self._safe_after(_fail)

        threading.Thread(target=worker, daemon=True).start()

    def _delete_selected_doc_action(self) -> None:
        if not self._selected_doc_id:
            self.doc_status_lbl.configure(text="Select a document card to delete.", fg=theme.WARNING)
            return
        for d in self.orchestrator.vector_store.list_documents():
            if d["doc_id"] == self._selected_doc_id:
                self.orchestrator.vector_store.delete_document(d["doc_id"])
                self._selected_doc_id = None
                self.doc_status_lbl.configure(text=f"Removed '{d['name']}' from index.", fg=theme.SUCCESS)
                break
        self._refresh_documents_view()

    def _search_rag_chunks(self) -> None:
        q = self.rag_query_entry.get().strip()
        self.rag_results_box.configure(state="normal")
        self.rag_results_box.delete("1.0", tk.END)
        if not q:
            self.rag_results_box.insert(tk.END, "Enter a search query to inspect matching document chunks.\n")
            self.rag_results_box.configure(state="disabled")
            return
        try:
            hits = self.orchestrator.vector_store.search_ranked(q, top_k=4, min_score=0.1)
            if not hits:
                self.rag_results_box.insert(tk.END, "No matching document chunks found.\n")
            else:
                for idx, r in enumerate(hits, 1):
                    self.rag_results_box.insert(
                        tk.END,
                        f"[{idx}] {r.doc_name} (Chunk #{r.chunk_index + 1}, Score={round(r.score, 3)}):\n{r.text.strip()[:260]}\n\n",
                    )
        except Exception as exc:
            self.rag_results_box.insert(tk.END, f"Retrieval error: {exc}\n")
        self.rag_results_box.configure(state="disabled")

    # ------------------------------------------------------------------
    # View 4: Tools & Security Audit
    # ------------------------------------------------------------------
    def _build_tools_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["tools"] = view

        top_grid = tk.Frame(view, bg=theme.BG_APP)
        top_grid.pack(fill="x", pady=(0, 10))

        # Left: Scrollable Tool Cards Catalog (clicking selects only; never executes)
        left_card = theme.make_glass_card(top_grid, padx=12, pady=10)
        left_card.pack(side="left", fill="both", expand=True, padx=(0, 8))
        tk.Label(
            left_card,
            text="Registered Sandboxed Tools",
            bg=theme.BG_SURFACE,
            fg=theme.ACCENT_PURPLE_LIGHT,
            font=theme.FONT_CARD_TITLE,
        ).pack(anchor="w", pady=(0, 6))

        cards_wrap = tk.Frame(left_card, bg=theme.BG_SURFACE, height=230)
        cards_wrap.pack(fill="both", expand=True)
        cards_wrap.pack_propagate(False)
        tools_outer, _tools_canvas, self.tool_cards_inner = theme.make_scrollable_frame(cards_wrap, bg=theme.BG_SURFACE)
        tools_outer.pack(fill="both", expand=True)

        self._tools_catalog = self.orchestrator.tool_mgr.list_tools()
        self._selected_tool_index: int = 0
        self._tool_running: bool = False
        self._tool_cards: list[tk.Frame] = []
        self._tool_result_lbls: Dict[str, tk.Label] = {}
        self._tool_last_results: Dict[str, str] = {}

        tool_icons = {
            "calculator": "🧮",
            "system_info": "💻",
            "time_tool": "🕒",
            "app_launcher": "🚀",
            "read_file": "📖",
            "write_file": "📝",
            "delete_file": "🗑️",
        }
        for idx, t in enumerate(self._tools_catalog):
            tname = t["name"]
            requires_perm = bool(t["is_dangerous"] or tname in ("write_file", "app_launcher"))
            perm_text = "Approval Required" if t["is_dangerous"] or tname == "write_file" else ("Whitelist" if tname == "app_launcher" else "Safe")
            perm_bg = theme.WARNING_DARK if requires_perm else theme.SUCCESS_DARK
            perm_fg = theme.WARNING if requires_perm else theme.SUCCESS

            tcard = theme.make_glass_card(
                self.tool_cards_inner,
                bg=theme.BG_SURFACE_ALT,
                border=theme.ACCENT_PURPLE if idx == 0 else theme.BORDER_GLASS,
                padx=10,
                pady=8,
            )
            tcard.pack(fill="x", pady=(0, 6), padx=2)
            self._tool_cards.append(tcard)

            hdr_row = tk.Frame(tcard, bg=theme.BG_SURFACE_ALT)
            hdr_row.pack(fill="x")
            title_lbl = tk.Label(
                hdr_row,
                text=f"{tool_icons.get(tname, '🛠️')}  {tname}",
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_PRIMARY,
                font=("Segoe UI", 9, "bold"),
            )
            title_lbl.pack(side="left")
            theme.make_badge(hdr_row, "Ready", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, padx=6, pady=1).pack(side="right", padx=(4, 0))
            theme.make_badge(hdr_row, perm_text, bg=perm_bg, fg=perm_fg, padx=6, pady=1).pack(side="right")

            desc_lbl = tk.Label(
                tcard,
                text=t["description"],
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_SECONDARY,
                font=theme.FONT_SMALL,
                anchor="w",
                wraplength=360,
                justify="left",
            )
            desc_lbl.pack(fill="x", pady=(3, 0))

            res_lbl = tk.Label(
                tcard,
                text="Last result: Not run yet",
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_MUTED,
                font=("Segoe UI", 8),
                anchor="w",
            )
            res_lbl.pack(fill="x", pady=(2, 0))
            self._tool_result_lbls[tname] = res_lbl

            for widget in (tcard, hdr_row, title_lbl, desc_lbl, res_lbl):
                widget.bind("<Button-1>", lambda _e, i=idx: self._select_tool(i))

        # Right: Tool Request Panel (matching Tool Approval & Rejection reference)
        right_card = theme.make_glass_card(top_grid, bg=theme.BG_SURFACE, border=theme.BORDER_GLOW, padx=14, pady=12, glow=theme.BORDER_GLOW_SOFT)
        right_card.pack(side="right", fill="both", expand=True, padx=(8, 0))

        req_hdr = tk.Frame(right_card, bg=theme.BG_SURFACE)
        req_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(req_hdr, text="🛡️ Tool Request", bg=theme.BG_SURFACE, fg=theme.TEXT_PRIMARY, font=theme.FONT_CARD_TITLE).pack(side="left")
        self.tool_req_badge = theme.make_badge(req_hdr, "Safe Tool", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, border=theme.SUCCESS, padx=8, pady=2)
        self.tool_req_badge.pack(side="right")

        self.tool_desc_lbl = tk.Label(right_card, text="", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, wraplength=420, justify="left")
        self.tool_desc_lbl.pack(anchor="w", pady=(0, 8))

        preview_card = theme.make_glass_card(right_card, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS, padx=10, pady=8)
        preview_card.pack(fill="x", pady=(0, 8))
        self.tool_proposed_lbl = tk.Label(
            preview_card,
            text="Proposed Action: —",
            bg=theme.BG_SURFACE_ALT,
            fg=theme.TEXT_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.tool_proposed_lbl.pack(fill="x")
        self.tool_target_lbl = tk.Label(
            preview_card,
            text="Target Resource: (none entered)",
            bg=theme.BG_SURFACE_ALT,
            fg=theme.ACCENT_BLUE_LIGHT,
            font=theme.FONT_MONO,
            anchor="w",
            wraplength=400,
            justify="left",
        )
        self.tool_target_lbl.pack(fill="x", pady=(2, 0))

        self.tool_arg_hint_lbl = tk.Label(
            right_card,
            text="Argument (expression / file path / app name):",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_SECONDARY,
            font=theme.FONT_SMALL,
        )
        self.tool_arg_hint_lbl.pack(anchor="w")
        arg_row = tk.Frame(right_card, bg=theme.BG_SURFACE)
        arg_row.pack(fill="x", pady=(2, 6))
        self.tool_arg_entry = theme.make_input(arg_row)
        self.tool_arg_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
        self.tool_arg_entry.bind("<KeyRelease>", lambda _e: self._update_tool_request_preview())
        self.btn_tool_browse = theme.make_button(arg_row, "Browse...", self._browse_tool_path, bg=theme.BG_SURFACE_ALT, pady=4)
        self.btn_tool_browse.pack(side="right")

        tk.Label(right_card, text="Content (only for write_file):", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(anchor="w")
        self.tool_content_entry = theme.make_input(right_card)
        self.tool_content_entry.pack(fill="x", ipady=5, pady=(2, 10))

        self._pending_tool_request: Optional[Dict[str, Any]] = None
        action_bar = tk.Frame(right_card, bg=theme.BG_SURFACE)
        action_bar.pack(fill="x")
        self.btn_run_tool = theme.make_button(action_bar, "▶ Execute / Request", self._run_selected_tool, bg=theme.ACCENT_PURPLE)
        self.btn_run_tool.pack(side="left")

        self.btn_tool_reject = theme.make_button(
            action_bar, "✕ Reject", self._reject_pending_tool_request, bg=theme.DANGER, state="disabled", padx=14, pady=6
        )
        self.btn_tool_reject.pack(side="right", padx=(6, 0))
        self.btn_tool_approve = theme.make_button(
            action_bar, "✓ Approve", self._approve_pending_tool_request, bg=theme.SUCCESS, state="disabled", padx=14, pady=6
        )
        self.btn_tool_approve.pack(side="right")

        # Output + Real Audit Log
        out_card = theme.make_glass_card(view, padx=12, pady=10)
        out_card.pack(fill="both", expand=True)
        hdr = tk.Frame(out_card, bg=theme.BG_SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="Tool Execution Result & Security Audit Log", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            side="left"
        )
        theme.make_button(hdr, "🔄 Refresh Audit", self._refresh_tools_audit, bg=theme.BG_SURFACE_ALT, pady=3).pack(side="right")

        self.tool_output_box = scrolledtext.ScrolledText(
            out_card, height=8, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, font=theme.FONT_MONO, relief="flat", state="disabled"
        )
        self.tool_output_box.pack(fill="both", expand=True)
        self._select_tool(0)

    def _clear_pending_tool_request(self) -> None:
        self._pending_tool_request = None
        if hasattr(self, "btn_tool_approve"):
            self.btn_tool_approve.configure(state="disabled")
            self.btn_tool_reject.configure(state="disabled")

    def _update_tool_request_preview(self) -> None:
        if not self._tools_catalog:
            return
        idx = min(max(0, getattr(self, "_selected_tool_index", 0)), len(self._tools_catalog) - 1)
        meta = self._tools_catalog[idx]
        tname = meta["name"]
        arg_val = self.tool_arg_entry.get().strip() if hasattr(self, "tool_arg_entry") else ""
        icons = {
            "calculator": "🧮",
            "system_info": "💻",
            "time_tool": "🕒",
            "app_launcher": "🚀",
            "read_file": "📖",
            "write_file": "📝",
            "delete_file": "🗑️",
        }
        self.tool_proposed_lbl.configure(text=f"Proposed Action:  {icons.get(tname, '🛠️')} {tname}")
        target_display = arg_val if arg_val else ("(system telemetry)" if tname in ("system_info", "time_tool") else "(enter target resource above)")
        self.tool_target_lbl.configure(text=f"Target Resource:  {target_display}")
        needs_approval = bool(meta["is_dangerous"] or tname == "write_file")
        if needs_approval:
            self.tool_req_badge.configure(text="Approval Required", bg=theme.WARNING_DARK, fg=theme.WARNING, highlightbackground=theme.WARNING)
        else:
            self.tool_req_badge.configure(text="Safe / Whitelisted", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, highlightbackground=theme.SUCCESS)

    def _select_tool(self, index: int) -> None:
        if not self._tools_catalog:
            return
        self._clear_pending_tool_request()
        self._selected_tool_index = min(max(0, int(index)), len(self._tools_catalog) - 1)
        for i, card in enumerate(self._tool_cards):
            try:
                card.configure(highlightbackground=theme.BORDER_GLOW if i == self._selected_tool_index else theme.BORDER_GLASS)
            except Exception:
                pass
        meta = self._tools_catalog[self._selected_tool_index]
        tname = meta["name"]
        hints = {
            "calculator": "Expression (example: (25 + 15) * 3):",
            "system_info": "Argument (none required for system_info):",
            "time_tool": "Argument (none required for time_tool):",
            "app_launcher": "Whitelisted App Name (e.g. notepad, calc, chrome, edge, explorer):",
            "read_file": "File Path to Read (or click Browse...):",
            "write_file": "Target File Path (enter file text in Content below):",
            "delete_file": "Target File Path to Delete (requires approval):",
        }
        self.tool_desc_lbl.configure(text=meta["description"])
        if hasattr(self, "tool_arg_hint_lbl"):
            self.tool_arg_hint_lbl.configure(text=hints.get(tname, "Argument (expression / file path / app name):"))
        self._update_tool_request_preview()

    def _select_tool_by_name(self, name: str) -> bool:
        for i, t in enumerate(self._tools_catalog):
            if t["name"] == name:
                self._select_tool(i)
                return True
        return False

    def _browse_tool_path(self) -> None:
        f_path = filedialog.askopenfilename(parent=self, title="Select File Path")
        if f_path:
            self.tool_arg_entry.delete(0, tk.END)
            self.tool_arg_entry.insert(0, f_path)
            self._update_tool_request_preview()

    def _build_selected_tool_args(self, tool_name: str) -> Dict[str, Any]:
        arg_val = self.tool_arg_entry.get().strip()
        content_val = self.tool_content_entry.get()
        if tool_name == "calculator":
            return {"expression": arg_val}
        if tool_name == "app_launcher":
            return {"app_name": arg_val}
        if tool_name in ("read_file", "delete_file"):
            return {"path": arg_val}
        if tool_name == "write_file":
            return {"path": arg_val, "content": content_val}
        return {}

    def _run_selected_tool(self) -> None:
        if getattr(self, "_tool_running", False) or not self._tools_catalog:
            return
        idx = min(max(0, getattr(self, "_selected_tool_index", 0)), len(self._tools_catalog) - 1)
        tool_name = self._tools_catalog[idx]["name"]
        args = self._build_selected_tool_args(tool_name)
        self._clear_pending_tool_request()
        self._update_tool_request_preview()

        self._tool_running = True
        self.btn_run_tool.configure(state="disabled", text="⏳ Running...")

        def worker() -> None:
            pending_req: Optional[Dict[str, Any]] = None
            try:
                res = self.orchestrator.tool_mgr.execute(tool_name, args, user_confirmed=False)
                if res.requires_confirmation and res.approval_token:
                    pending_req = {
                        "tool_name": tool_name,
                        "args": args,
                        "token": res.approval_token,
                        "prompt": res.confirmation_prompt or f"Confirm {tool_name}?",
                    }
                    msg = (
                        f"[{tool_name}] awaiting approval (single-use token issued)\n"
                        f"prompt={pending_req['prompt']}\n"
                    )
                    summary = "⏳ Awaiting Approve / Reject"
                    ok_flag = True
                else:
                    msg = f"[{tool_name}] success={res.success}\noutput={res.output}\nerror={res.error}\n"
                    summary = f"✓ {str(res.output)[:48]}" if res.success else f"✕ {str(res.error or 'Failed')[:48]}"
                    ok_flag = bool(res.success)
            except Exception as exc:
                msg = f"[{tool_name}] success=False\noutput=None\nerror={exc}\n"
                summary = f"✕ {str(exc)[:48]}"
                ok_flag = False

            def _finish() -> None:
                self._tool_running = False
                self.btn_run_tool.configure(state="normal", text="▶ Execute / Request")
                if pending_req is not None:
                    self._pending_tool_request = pending_req
                    self.btn_tool_approve.configure(state="normal")
                    self.btn_tool_reject.configure(state="normal")
                    self.tool_proposed_lbl.configure(text=f"Proposed Action:  {pending_req['prompt']}")
                self._tool_last_results[tool_name] = summary
                lbl = self._tool_result_lbls.get(tool_name)
                if lbl:
                    lbl.configure(
                        text=f"Last result: {summary}",
                        fg=theme.WARNING if pending_req is not None else (theme.SUCCESS if ok_flag else theme.DANGER),
                    )
                self._display_tool_result_and_audit(msg)

            self._safe_after(_finish)

        threading.Thread(target=worker, daemon=True).start()

    def _approve_pending_tool_request(self) -> None:
        pending = getattr(self, "_pending_tool_request", None)
        if not pending or getattr(self, "_tool_running", False):
            return
        self._tool_running = True
        self._clear_pending_tool_request()
        self.btn_run_tool.configure(state="disabled", text="⏳ Executing...")
        tname = pending["tool_name"]
        args = pending["args"]
        token = pending["token"]

        def worker() -> None:
            try:
                res = self.orchestrator.tool_mgr.execute(tname, args, approval_token=token)
                msg = f"[{tname}] success={res.success}\noutput={res.output}\nerror={res.error}\n"
                summary = f"✓ {str(res.output)[:48]}" if res.success else f"✕ {str(res.error or 'Failed')[:48]}"
                ok_flag = bool(res.success)
            except Exception as exc:
                msg = f"[{tname}] success=False\noutput=None\nerror={exc}\n"
                summary = f"✕ {str(exc)[:48]}"
                ok_flag = False

            def _finish() -> None:
                self._tool_running = False
                self.btn_run_tool.configure(state="normal", text="▶ Execute / Request")
                self._tool_last_results[tname] = summary
                lbl = self._tool_result_lbls.get(tname)
                if lbl:
                    lbl.configure(text=f"Last result: {summary}", fg=theme.SUCCESS if ok_flag else theme.DANGER)
                self._display_tool_result_and_audit(msg)

            self._safe_after(_finish)

        threading.Thread(target=worker, daemon=True).start()

    def _reject_pending_tool_request(self) -> None:
        pending = getattr(self, "_pending_tool_request", None)
        if not pending or getattr(self, "_tool_running", False):
            return
        self._clear_pending_tool_request()
        tname = pending["tool_name"]
        self.orchestrator.tool_mgr.reject_approval(pending["token"], reason="Rejected by user in Tools panel")
        msg = f"[{tname}] success=False\noutput=None\nerror=Operation rejected by user in Tools panel.\n"
        self._tool_last_results[tname] = "✕ Rejected by user"
        lbl = self._tool_result_lbls.get(tname)
        if lbl:
            lbl.configure(text="Last result: ✕ Rejected by user", fg=theme.DANGER)
        self._display_tool_result_and_audit(msg)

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
        hdr_row = tk.Frame(top_card, bg=theme.BG_SURFACE)
        hdr_row.pack(fill="x")
        tk.Label(hdr_row, text="Task Goal or Study Topic:", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(side="left")
        self.plan_mode_lbl = theme.make_badge(hdr_row, "Ready to Plan", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY, padx=8, pady=2)
        self.plan_mode_lbl.pack(side="right")

        row = tk.Frame(top_card, bg=theme.BG_SURFACE)
        row.pack(fill="x", pady=(6, 0))
        self.planner_goal_entry = theme.make_input(row)
        self.planner_goal_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 10))
        self.planner_goal_entry.insert(0, "Build a Python script to organize notes")

        self.btn_gen_plan = theme.make_button(row, "⚡ Generate Plan", self._generate_plan_action, bg=theme.ACCENT_BLUE, padx=14, pady=7)
        self.btn_gen_plan.pack(side="left", padx=(0, 10))
        self.btn_exec_plan = theme.make_button(row, "▶ Execute Plan", self._execute_plan_action, bg=theme.ACCENT_PURPLE, padx=14, pady=7)
        self.btn_exec_plan.pack(side="right")
        self._planner_busy: bool = False
        self._rendered_plan_cards: list[Dict[str, Any]] = []

        steps_card = theme.make_glass_card(view, padx=12, pady=10)
        steps_card.pack(fill="both", expand=True, pady=(0, 10))
        plan_outer, _plan_canvas, self.plan_cards_inner = theme.make_scrollable_frame(steps_card, bg=theme.BG_SURFACE)
        plan_outer.pack(fill="both", expand=True)

        log_card = theme.make_glass_card(view, padx=10, pady=8)
        log_card.pack(fill="x")
        self.plan_log_box = scrolledtext.ScrolledText(
            log_card, height=6, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, relief="flat", state="disabled"
        )
        self.plan_log_box.pack(fill="x")
        self._render_plan_tree()

    def _render_plan_tree(self) -> None:
        for child in self.plan_cards_inner.winfo_children():
            child.destroy()
        self._rendered_plan_cards.clear()

        if not self._current_plan or not self._current_plan.steps:
            self.plan_mode_lbl.configure(text="Ready to Plan", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY)
            tk.Label(
                self.plan_cards_inner,
                text="Enter a task goal or study topic above and click 'Generate Plan' to create a structured timeline.",
                bg=theme.BG_SURFACE,
                fg=theme.TEXT_SECONDARY,
                font=theme.FONT_BODY,
                pady=26,
            ).pack(fill="x")
            return

        is_exec = getattr(self._current_plan, "is_executable", True)
        if not is_exec:
            self.plan_mode_lbl.configure(text="📚 Study Schedule (Non-Executable)", bg=theme.WARNING_DARK, fg=theme.WARNING)
        else:
            self.plan_mode_lbl.configure(text=f"⚡ Executable {self._current_plan.category.value.replace('_', ' ').title()} Plan", bg=theme.BG_SURFACE_ALT, fg=theme.ACCENT_BLUE_LIGHT)

        state_styles = {
            "pending": ("PENDING", theme.BG_SURFACE, theme.TEXT_SECONDARY, theme.BORDER_GLASS),
            "running": ("RUNNING", "#1E3A8A", theme.ACCENT_BLUE_LIGHT, theme.ACCENT_BLUE),
            "completed": ("COMPLETED", theme.SUCCESS_DARK, theme.SUCCESS, theme.SUCCESS),
            "failed": ("FAILED", theme.DANGER_DARK, theme.DANGER, theme.DANGER),
            "rejected": ("REJECTED", theme.WARNING_DARK, theme.WARNING, theme.WARNING),
            "blocked": ("BLOCKED", "#27272A", theme.TEXT_MUTED, theme.BORDER_GLASS),
        }

        for s in self._current_plan.steps:
            st_key = s.state.value
            badge_txt, badge_bg, badge_fg, border_col = state_styles.get(
                st_key, (st_key.upper(), theme.BG_SURFACE, theme.TEXT_SECONDARY, theme.BORDER_GLASS)
            )
            step_card = theme.make_glass_card(self.plan_cards_inner, bg=theme.BG_SURFACE_ALT, border=border_col, padx=12, pady=9)
            step_card.pack(fill="x", pady=(0, 8), padx=2)

            top = tk.Frame(step_card, bg=theme.BG_SURFACE_ALT)
            top.pack(fill="x", pady=(0, 4))

            theme.make_badge(top, f"Step {s.step_id}", bg=theme.ACCENT_PURPLE, fg="#FFFFFF", padx=7, pady=2).pack(side="left", padx=(0, 8))
            tk.Label(top, text=s.title, bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side="left")

            theme.make_badge(top, badge_txt, bg=badge_bg, fg=badge_fg, padx=8, pady=2).pack(side="right", padx=(6, 0))
            theme.make_badge(top, s.action_type.upper(), bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, padx=7, pady=2).pack(side="right", padx=(6, 0))
            handler_label = "Self-Study" if s.action_type == "study" else (s.tool_name or "LLM/Local")
            tk.Label(top, text=handler_label, bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_MUTED, font=theme.FONT_SMALL).pack(side="right")

            tk.Label(
                step_card,
                text=s.description,
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_SECONDARY,
                font=theme.FONT_SMALL,
                anchor="w",
                justify="left",
                wraplength=760,
            ).pack(fill="x")

            self._rendered_plan_cards.append(
                {
                    "step_id": s.step_id,
                    "title": s.title,
                    "category": s.action_type,
                    "state": st_key,
                    "card": step_card,
                }
            )

    def _generate_plan_action(self) -> None:
        if getattr(self, "_planner_busy", False):
            return
        goal = self.planner_goal_entry.get().strip()
        err = TaskPlanner.validate_goal(goal)
        if err:
            self._current_plan = None
            self._render_plan_tree()
            self.plan_log_box.configure(state="normal")
            self.plan_log_box.delete("1.0", tk.END)
            self.plan_log_box.insert(tk.END, f"[Validation Error]: {err}\n")
            self.plan_log_box.configure(state="disabled")
            messagebox.showwarning("Invalid Goal", err, parent=self)
            return

        self._planner_busy = True
        self.btn_gen_plan.configure(state="disabled", text="⏳ Planning...")
        self.btn_exec_plan.configure(state="disabled")
        self.plan_log_box.configure(state="normal")
        self.plan_log_box.delete("1.0", tk.END)
        self.plan_log_box.insert(tk.END, f"Generating structured plan for: {goal}...\n")
        self.plan_log_box.configure(state="disabled")

        def worker() -> None:
            try:
                llm_prov = getattr(self.llm.model_mgr, "active_provider", None)
                plan = TaskPlanner.create_plan_for_goal(goal, llm_provider=llm_prov)
                err_msg = None
            except Exception as exc:
                plan = None
                err_msg = str(exc)

            def _apply() -> None:
                self._planner_busy = False
                self.btn_gen_plan.configure(state="normal", text="⚡ Generate Plan")
                self.btn_exec_plan.configure(state="normal")
                if err_msg or plan is None:
                    self._current_plan = None
                    self._render_plan_tree()
                    self._append_plan_log(f"[Planning Error]: {err_msg or 'Unable to generate plan.'}\n")
                    return
                self._current_plan = plan
                self._render_plan_tree()
                mode_note = (
                    "Study / advisory plan generated (human study steps; automated tool execution disabled)."
                    if not getattr(plan, "is_executable", True)
                    else f"Generated {plan.category.value} plan with {len(plan.steps)} steps."
                )
                self._append_plan_log(f"{mode_note}\n")

            self._safe_after(_apply)

        threading.Thread(target=worker, daemon=True).start()

    def _execute_plan_action(self) -> None:
        if getattr(self, "_planner_busy", False):
            return
        goal = self.planner_goal_entry.get().strip()
        err = TaskPlanner.validate_goal(goal)
        if err:
            self.plan_log_box.configure(state="normal")
            self.plan_log_box.delete("1.0", tk.END)
            self.plan_log_box.insert(tk.END, f"[Validation Error]: {err}\n")
            self.plan_log_box.configure(state="disabled")
            messagebox.showwarning("Invalid Goal", err, parent=self)
            return

        self._planner_busy = True
        self.btn_gen_plan.configure(state="disabled")
        self.btn_exec_plan.configure(state="disabled", text="⏳ Executing...")
        self.plan_log_box.configure(state="normal")
        self.plan_log_box.delete("1.0", tk.END)
        self.plan_log_box.configure(state="disabled")

        existing_plan = self._current_plan if (self._current_plan and self._current_plan.goal == goal) else None

        def worker() -> None:
            try:
                plan = existing_plan
                if plan is None:
                    llm_prov = getattr(self.llm.model_mgr, "active_provider", None)
                    plan = TaskPlanner.create_plan_for_goal(goal, llm_provider=llm_prov)
                    self._safe_after(lambda p=plan: (setattr(self, "_current_plan", p), self._render_plan_tree()))

                if not getattr(plan, "is_executable", True):
                    notice = (
                        "This is a learning/advisory plan. Automated computer-tool execution is skipped "
                        "so study steps are not falsely marked completed.\n"
                    )
                    self._safe_after(lambda n=notice: self._append_plan_log(n))
                    self._safe_after(lambda: messagebox.showinfo("Study / Advisory Plan", notice, parent=self))
                    return

                step_cb = lambda _step, prompt: self._request_tool_approval_threadsafe(prompt)
                for update in self.orchestrator.agent_executor.execute_plan_stream(
                    plan,
                    custom_action_handler=lambda step: self.orchestrator._execute_plan_step(step, goal=goal),
                    confirmation_callback=step_cb,
                ):
                    self._safe_after(lambda u=update: self._append_plan_log(u))
                    self._safe_after(self._render_plan_tree)
            finally:
                def _done() -> None:
                    self._planner_busy = False
                    self.btn_gen_plan.configure(state="normal")
                    self.btn_exec_plan.configure(state="normal", text="▶ Execute Plan")

                self._safe_after(_done)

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

        cards_grid = tk.Frame(view, bg=theme.BG_APP)
        cards_grid.pack(fill="x", pady=(0, 10))
        for col_idx in range(2):
            cards_grid.grid_columnconfigure(col_idx, weight=1, uniform="statuscol")

        self._status_cards: Dict[str, tuple[tk.Label, tk.Label]] = {}
        card_defs = [
            ("ollama", "🔌 Ollama Connection"),
            ("model", "🤖 Selected Model"),
            ("models", "📦 Model Availability"),
            ("memory", "🧠 Memory Storage"),
            ("rag", "📄 Document Index"),
            ("web", "🌐 Web Access"),
            ("health", "🛡️ Application Health"),
        ]
        for idx, (ckey, ctitle) in enumerate(card_defs):
            r, c = divmod(idx, 2)
            scard = theme.make_glass_card(cards_grid, bg=theme.BG_SURFACE_ALT, padx=12, pady=9)
            if idx == len(card_defs) - 1 and len(card_defs) % 2 == 1:
                scard.grid(row=r, column=0, columnspan=2, sticky="nsew", padx=4, pady=4)
            else:
                scard.grid(row=r, column=c, sticky="nsew", padx=4, pady=4)
            top = tk.Frame(scard, bg=theme.BG_SURFACE_ALT)
            top.pack(fill="x")
            tk.Label(top, text=ctitle, bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL).pack(side="left")
            badge_lbl = theme.make_badge(top, "Checking...", bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, padx=7, pady=1)
            badge_lbl.pack(side="right")
            val_lbl = tk.Label(
                scard,
                text="—",
                bg=theme.BG_SURFACE_ALT,
                fg=theme.TEXT_PRIMARY,
                font=("Segoe UI", 9, "bold"),
                anchor="w",
                wraplength=360,
                justify="left",
            )
            val_lbl.pack(fill="x", pady=(4, 0))
            self._status_cards[ckey] = (val_lbl, badge_lbl)

        card = theme.make_glass_card(view, padx=14, pady=12)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="Detailed Telemetry Output", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_CARD_TITLE, anchor="w").pack(
            fill="x", pady=(0, 6)
        )
        self.status_text = scrolledtext.ScrolledText(
            card, height=8, wrap="word", bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY, font=theme.FONT_MONO, relief="flat", state="disabled"
        )
        self.status_text.pack(fill="both", expand=True)

    def _refresh_status_view(self) -> None:
        web_enabled = bool(self.web_enabled_var.get())
        self.status_text.configure(state="normal")
        self.status_text.delete("1.0", tk.END)
        self.status_text.insert(tk.END, "Refreshing system telemetry...\n")
        self.status_text.configure(state="disabled")

        def worker() -> None:
            try:
                sys_res = SystemInfoTool().execute()
                time_res = TimeTool().execute()
                llm_status = self.llm.model_mgr.get_status()
                net_online = self.monitor.is_online()
                sim_off = self.monitor.is_simulated_offline()

                docs = self.orchestrator.vector_store.list_documents()
                doc_count = len(docs)
                chunk_total = sum(int(d.get("chunk_count", 0) or 0) for d in docs)
                mem_count = len(self.orchestrator.memory_mgr.get_all_facts())
                sess_count = len(self.orchestrator.memory_mgr.list_saved_sessions())
                installed_models = llm_status.get("installed_models") or []
                ollama_ok = bool(llm_status.get("is_available"))
                cfg_model = str(llm_status.get("configured_model") or self.llm.model)
                strict_tok = bool(getattr(self.orchestrator.tool_mgr, "strict_tokens", True))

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
                        f"  configured_model: {cfg_model}",
                        f"  ollama_available: {ollama_ok}",
                        f"  installed_models: {', '.join(installed_models) or 'None detected'}",
                        f"  network_online: {net_online}",
                        f"  simulated_offline: {sim_off}",
                        f"  web_search_enabled: {web_enabled}",
                        "",
                        "=== KNOWLEDGE, MEMORY & SECURITY ===",
                        f"  verified_facts: {self.ke.count_facts()}",
                        f"  pending_conflicts: {len(self.ke.get_review_queue('PENDING'))}",
                        f"  indexed_rag_docs: {doc_count}",
                        f"  long_term_memories: {mem_count}",
                        f"  strict_tokens: {strict_tok}",
                    ]
                )
                rendered = "\n".join(lines) + "\n"

                disk_gb = sys_res.output.get("disk_total_gb", "?") if sys_res.success else "?"
                disk_free = sys_res.output.get("disk_free_gb", "?") if sys_res.success else "?"
                card_payload = {
                    "ollama": (
                        "Local runtime reachable at localhost" if ollama_ok else "Ollama server not reachable (Fallback active)",
                        "Connected" if ollama_ok else "Unavailable",
                        theme.SUCCESS_DARK if ollama_ok else theme.DANGER_DARK,
                        theme.SUCCESS if ollama_ok else theme.DANGER,
                    ),
                    "model": (
                        cfg_model,
                        "Active" if ollama_ok else "Configured",
                        theme.BG_SURFACE,
                        theme.ACCENT_PURPLE_LIGHT,
                    ),
                    "models": (
                        ", ".join(installed_models) if installed_models else "No local models listed",
                        f"{len(installed_models)} Found" if installed_models else "0 Found",
                        theme.SUCCESS_DARK if installed_models else theme.WARNING_DARK,
                        theme.SUCCESS if installed_models else theme.WARNING,
                    ),
                    "memory": (
                        f"{mem_count} long-term facts • {sess_count} saved sessions",
                        "Enabled" if getattr(self.orchestrator.memory_mgr, "is_enabled", True) else "Paused",
                        theme.SUCCESS_DARK if getattr(self.orchestrator.memory_mgr, "is_enabled", True) else theme.WARNING_DARK,
                        theme.SUCCESS if getattr(self.orchestrator.memory_mgr, "is_enabled", True) else theme.WARNING,
                    ),
                    "rag": (
                        f"{doc_count} indexed documents • {chunk_total} vector chunks",
                        "Indexed" if doc_count > 0 else "Empty",
                        theme.BG_SURFACE,
                        theme.ACCENT_BLUE_LIGHT,
                    ),
                    "web": (
                        "Blocked by Simulated Offline" if sim_off else ("DuckDuckGo ready" if (web_enabled and net_online) else ("Web OFF by user" if not web_enabled else "Device Offline")),
                        "SIM OFFLINE" if sim_off else ("Web ON" if (web_enabled and net_online) else "Web OFF"),
                        theme.DANGER_DARK if sim_off else (theme.SUCCESS_DARK if (web_enabled and net_online) else theme.BG_SURFACE),
                        theme.DANGER if sim_off else (theme.SUCCESS if (web_enabled and net_online) else theme.TEXT_SECONDARY),
                    ),
                    "health": (
                        f"Disk: {disk_free}/{disk_gb} GB free • Strict Single-Use Tokens: {strict_tok}",
                        "Healthy" if strict_tok else "Warning",
                        theme.SUCCESS_DARK if strict_tok else theme.WARNING_DARK,
                        theme.SUCCESS if strict_tok else theme.WARNING,
                    ),
                }
            except Exception as exc:
                rendered = f"Telemetry refresh failed: {exc}\n"
                card_payload = {}

            def _apply() -> None:
                for k, (val_txt, b_txt, b_bg, b_fg) in card_payload.items():
                    pair = self._status_cards.get(k)
                    if pair:
                        val_lbl, badge_lbl = pair
                        val_lbl.configure(text=val_txt)
                        badge_lbl.configure(text=b_txt, bg=b_bg, fg=b_fg)
                self.status_text.configure(state="normal")
                self.status_text.delete("1.0", tk.END)
                self.status_text.insert(tk.END, rendered)
                self.status_text.configure(state="disabled")

            self._safe_after(_apply)

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # View 7: Settings (Tabbed Neon Panel with ToggleSwitches)
    # ------------------------------------------------------------------
    def _build_settings_view(self) -> None:
        view = tk.Frame(self.content_area, bg=theme.BG_APP)
        self._views["settings"] = view

        # Horizontal Tab Strip matching reference: General | Model | Web | Memory
        tab_bar = theme.make_glass_card(view, bg=theme.BG_SURFACE, padx=12, pady=10)
        tab_bar.pack(fill="x", pady=(0, 10))
        self._settings_tab_buttons: Dict[str, tk.Button] = {}
        self._settings_tab_frames: Dict[str, tk.Frame] = {}
        self._active_settings_tab: str = "general"

        for tkey, tlabel in (("general", "General"), ("model", "Model"), ("web", "Web"), ("memory", "Memory")):
            tbtn = theme.make_button(
                tab_bar,
                tlabel,
                lambda k=tkey: self.show_settings_tab(k),
                bg=theme.ACCENT_PURPLE if tkey == "general" else theme.BG_SURFACE_ALT,
                fg="#FFFFFF" if tkey == "general" else theme.TEXT_SECONDARY,
                padx=18,
                pady=6,
                border=theme.BORDER_GLASS,
            )
            tbtn.pack(side="left", padx=(0, 8))
            self._settings_tab_buttons[tkey] = tbtn

        s_outer, _s_canvas, s_inner = theme.make_scrollable_frame(view, bg=theme.BG_APP)
        s_outer.pack(fill="both", expand=True)

        def _make_toggle_row(parent: tk.Misc, title: str, subtitle: str, var: tk.BooleanVar, cmd: Callable[[], None]) -> None:
            row_card = theme.make_glass_card(parent, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS, padx=14, pady=10)
            row_card.pack(fill="x", pady=(0, 8))
            left = tk.Frame(row_card, bg=theme.BG_SURFACE_ALT)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=title, bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(left, text=subtitle, bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, anchor="w").pack(fill="x")
            theme.ToggleSwitch(row_card, variable=var, command=cmd, bg=theme.BG_SURFACE_ALT).pack(side="right", padx=(12, 0))

        # Tab 1: General
        gen_frame = theme.make_glass_card(s_inner, bg=theme.BG_SURFACE, padx=16, pady=14)
        self._settings_tab_frames["general"] = gen_frame
        tk.Label(gen_frame, text="General Privacy & Runtime Controls", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 10)
        )
        _make_toggle_row(
            gen_frame,
            "Enable Web Intelligence",
            "Allow DuckDuckGo lookup for recent external queries when device is online.",
            self.web_enabled_var,
            self._apply_web_checkbox,
        )
        _make_toggle_row(
            gen_frame,
            "Force Simulated Offline Mode",
            "Immediately block all outbound search and knowledge feed sync calls.",
            self.sim_offline_var,
            self._apply_offline_checkbox,
        )
        _make_toggle_row(
            gen_frame,
            "Enable Local Memory Persistence",
            "Store conversation turns and remembered personal facts locally in JSON.",
            self.memory_enabled_var,
            self._apply_memory_checkbox,
        )
        gen_actions = tk.Frame(gen_frame, bg=theme.BG_SURFACE)
        gen_actions.pack(fill="x", pady=(6, 0))
        theme.make_button(gen_actions, "💾 Create DB Backup", self._create_backup_action, bg=theme.SUCCESS).pack(side="right")

        # Tab 2: Model
        mod_frame = theme.make_glass_card(s_inner, bg=theme.BG_SURFACE, padx=16, pady=14)
        self._settings_tab_frames["model"] = mod_frame
        tk.Label(mod_frame, text="Local Ollama Model Selection", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 4)
        )
        tk.Label(
            mod_frame,
            text="Switch between verified Ollama models installed locally on http://127.0.0.1:11434.",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_SECONDARY,
            font=theme.FONT_SMALL,
        ).pack(anchor="w", pady=(0, 10))
        mrow = tk.Frame(mod_frame, bg=theme.BG_SURFACE)
        mrow.pack(fill="x")
        self.model_combo = ttk.Combobox(mrow, style="Dark.TCombobox", state="readonly", width=36)
        self.model_combo.pack(side="left", padx=(0, 8))
        theme.make_button(mrow, "Apply Model", self._apply_selected_model, bg=theme.ACCENT_PURPLE).pack(side="left", padx=4)
        theme.make_button(mrow, "🔄 Refresh List", self._refresh_settings_models, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS).pack(side="left", padx=4)

        # Tab 3: Web
        web_frame = theme.make_glass_card(s_inner, bg=theme.BG_SURFACE, padx=16, pady=14)
        self._settings_tab_frames["web"] = web_frame
        tk.Label(web_frame, text="Web Search & Trusted Sync Controls", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 10)
        )
        _make_toggle_row(
            web_frame,
            "Enable Web Intelligence (DuckDuckGo)",
            "Only queries external search when online and explicit real-time info is needed.",
            self.web_enabled_var,
            self._apply_web_checkbox,
        )
        _make_toggle_row(
            web_frame,
            "Force Simulated Offline Mode",
            "Hardware-style killswitch disabling all outbound web and feed requests.",
            self.sim_offline_var,
            self._apply_offline_checkbox,
        )
        w_actions = tk.Frame(web_frame, bg=theme.BG_SURFACE)
        w_actions.pack(fill="x", pady=(6, 0))
        theme.make_button(w_actions, "🔄 Sync Sources Now", self._on_sync_clicked, bg=theme.ACCENT_PURPLE).pack(side="left", padx=(0, 8))
        theme.make_button(w_actions, "⚖️ Conflict Queue", self._show_review_window, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS).pack(side="left")

        # Tab 4: Memory & Knowledge Base
        mem_frame = theme.make_glass_card(s_inner, bg=theme.BG_SURFACE, padx=16, pady=14)
        self._settings_tab_frames["memory"] = mem_frame
        tk.Label(mem_frame, text="Memory & Knowledge Base Management", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_CARD_TITLE).pack(
            anchor="w", pady=(0, 10)
        )
        _make_toggle_row(
            mem_frame,
            "Enable Local Memory Persistence",
            "Controls whether OfflineMind saves new preferences, facts, and conversation turns.",
            self.memory_enabled_var,
            self._apply_memory_checkbox,
        )
        krow = tk.Frame(mem_frame, bg=theme.BG_SURFACE)
        krow.pack(fill="x", pady=(6, 0))
        theme.make_button(krow, "➕ Add Verified Fact", self._show_add_fact_window, bg=theme.ACCENT_BLUE).pack(side="left", padx=(0, 6))
        theme.make_button(krow, "📥 Import JSON Feed", self._show_import_window, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS).pack(side="left", padx=6)
        theme.make_button(krow, "📤 Export Memory JSON", self._export_memory_action, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS).pack(side="left", padx=6)
        theme.make_button(krow, "💾 Create DB Backup", self._create_backup_action, bg=theme.SUCCESS).pack(side="right")

        self.show_settings_tab("general")

    def show_settings_tab(self, tab_key: str) -> None:
        if tab_key not in self._settings_tab_frames:
            return
        self._active_settings_tab = tab_key
        for k, frame in self._settings_tab_frames.items():
            if k == tab_key:
                frame.pack(fill="x", pady=(0, 10))
            else:
                frame.pack_forget()
        for k, btn in self._settings_tab_buttons.items():
            if k == tab_key:
                btn._base_bg = theme.ACCENT_PURPLE  # type: ignore[attr-defined]
                btn.configure(bg=theme.ACCENT_PURPLE, fg="#FFFFFF")
            else:
                btn._base_bg = theme.BG_SURFACE_ALT  # type: ignore[attr-defined]
                btn.configure(bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY)

    def _apply_memory_checkbox(self) -> None:
        self.orchestrator.memory_mgr.is_enabled = bool(self.memory_enabled_var.get())
        self._update_status_badges()

    def _apply_web_checkbox(self) -> None:
        enabled = bool(self.web_enabled_var.get())
        self.orchestrator.set_web_search_enabled(enabled)
        self._update_status_badges()

    def _apply_offline_checkbox(self) -> None:
        sim = bool(self.sim_offline_var.get())
        self.monitor.set_simulated_offline(sim)
        self._update_status_badges()

    def _refresh_settings_models(self) -> None:
        active = self.llm.model_mgr.active_model
        if active and not self.model_combo.get().strip():
            self.model_combo["values"] = [active]
            self.model_combo.set(active)

        def worker() -> None:
            models = []
            try:
                if self.llm.model_mgr.active_provider.is_available():
                    models = self.llm.model_mgr.active_provider.list_models()
            except Exception:
                models = []
            current_active = self.llm.model_mgr.active_model
            if current_active and current_active not in models:
                models = [current_active] + models

            def _apply() -> None:
                self.model_combo["values"] = models
                if current_active:
                    self.model_combo.set(current_active)

            self._safe_after(_apply)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_selected_model(self) -> None:
        chosen = self.model_combo.get().strip()
        if not chosen:
            messagebox.showwarning("Select Model", "Please select a local model first.", parent=self)
            return

        def worker() -> None:
            ok, msg = self.llm.model_mgr.validate_and_switch_model(chosen)

            def _apply() -> None:
                if ok:
                    self.llm.model = chosen
                    self._update_status_badges()
                    messagebox.showinfo("Model Updated", msg, parent=self)
                else:
                    messagebox.showwarning("Model Unavailable", msg, parent=self)

            self._safe_after(_apply)

        threading.Thread(target=worker, daemon=True).start()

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
                self._safe_after(lambda: messagebox.showwarning("No Sources", "No trusted sources configured.", parent=self))
                return
            failed = [r for r in results if r.status == "FAILED"]
            total_up = sum(r.facts_updated for r in results)
            total_add = sum(r.facts_added for r in results)
            if failed:
                summary = f"Sync completed with warnings.\nUpdated: {total_up}, Added: {total_add}, Failed: {len(failed)}"
                self._safe_after(lambda s=summary: messagebox.showwarning("Sync Warning", s, parent=self))
            else:
                summary = f"Sync succeeded!\nUpdated: {total_up}, Added: {total_add}"
                self._safe_after(lambda s=summary: messagebox.showinfo("Sync Success", s, parent=self))
            self._safe_after(self._update_status_badges)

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
                self.net_badge.configure(text="● ONLINE", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, highlightbackground=theme.SUCCESS)
                self.sidebar_status_lbl.configure(text="● Online Mode Ready", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, highlightbackground=theme.SUCCESS)
            elif is_sim:
                self.net_badge.configure(text="● SIM OFFLINE", bg=theme.DANGER_DARK, fg=theme.DANGER, highlightbackground=theme.DANGER)
                self.sidebar_status_lbl.configure(text="● Simulated Offline", bg=theme.WARNING_DARK, fg=theme.WARNING, highlightbackground=theme.WARNING)
            else:
                self.net_badge.configure(text="● OFFLINE", bg=theme.DANGER_DARK, fg=theme.DANGER, highlightbackground=theme.DANGER)
                self.sidebar_status_lbl.configure(text="● Offline Mode Ready", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, highlightbackground=theme.SUCCESS)

            if is_sim:
                self.btn_toggle_offline._base_bg = theme.DANGER  # type: ignore[attr-defined]
                self.btn_toggle_offline.configure(text="🌐 Go Online", bg=theme.DANGER, fg="#FFFFFF")
            else:
                self.btn_toggle_offline._base_bg = theme.BG_SURFACE_ALT  # type: ignore[attr-defined]
                self.btn_toggle_offline.configure(text="🔒 Force Offline", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_PRIMARY)

            if ollama_ok:
                self.engine_badge.configure(text=f"🟢 {self.llm.model}", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, highlightbackground=theme.SUCCESS)
            else:
                self.engine_badge.configure(text=f"⚠️ {self.llm.model} (Fallback)", bg=theme.BG_SURFACE_ALT, fg=theme.WARNING, highlightbackground=theme.BORDER_GLASS)

            if web_on and is_online:
                self.btn_web_toggle._base_bg = theme.SUCCESS_DARK  # type: ignore[attr-defined]
                self.btn_web_toggle.configure(text="● Web: ON", bg=theme.SUCCESS_DARK, fg=theme.SUCCESS, highlightbackground=theme.SUCCESS)
            elif web_on and not is_online:
                self.btn_web_toggle._base_bg = theme.BG_SURFACE_ALT  # type: ignore[attr-defined]
                self.btn_web_toggle.configure(text="● Web: OFFLINE", bg=theme.BG_SURFACE_ALT, fg=theme.WARNING, highlightbackground=theme.BORDER_GLASS)
            else:
                self.btn_web_toggle._base_bg = theme.BG_SURFACE_ALT  # type: ignore[attr-defined]
                self.btn_web_toggle.configure(text="● Web: OFF", bg=theme.BG_SURFACE_ALT, fg=theme.TEXT_SECONDARY, highlightbackground=theme.BORDER_GLASS)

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
