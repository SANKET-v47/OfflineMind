"""Dark-themed modal dialogs for tool approvals, audit history, conflict review, and knowledge import."""

from __future__ import annotations
import json
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
from typing import Callable, Optional

from offlinemind.core.knowledge_engine import KnowledgeEngine
from offlinemind.core.models import Fact
from offlinemind.ui import theme


class ToolApprovalDialog(tk.Toplevel):
    """Thread-safe modal approval dialog for dangerous tool operations."""

    def __init__(self, parent: tk.Misc, prompt_text: str):
        super().__init__(parent)
        self.approved: bool = False
        self.title("Tool Security Approval Required")
        self.geometry("560x360")
        self.minsize(480, 320)
        self.configure(bg=theme.BG_APP)
        self.transient(parent)

        container = theme.make_glass_card(self, bg=theme.BG_SURFACE, border=theme.ACCENT_PURPLE, padx=20, pady=18)
        container.pack(fill="both", expand=True, padx=14, pady=14)

        badge_row = tk.Frame(container, bg=theme.BG_SURFACE)
        badge_row.pack(fill="x")
        theme.make_badge(
            badge_row,
            text="🛡️ TOOL REQUEST",
            bg=theme.ACCENT_PURPLE,
            fg="#FFFFFF",
            padx=9,
            pady=3,
        ).pack(side="left")
        tk.Label(
            badge_row,
            text="Single-use token authorization",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_SECONDARY,
            font=theme.FONT_SMALL,
        ).pack(side="right")

        tk.Label(
            container,
            text="Protected operation requires your confirmation:",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_CARD_TITLE,
            anchor="w",
        ).pack(fill="x", pady=(12, 8))

        action_summary, target_resource, why_text = self._parse_prompt_details(prompt_text)

        detail_card = theme.make_glass_card(container, bg=theme.BG_SURFACE_ALT, border=theme.BORDER_GLASS, padx=12, pady=10)
        detail_card.pack(fill="both", expand=True)

        tk.Label(
            detail_card,
            text=f"Proposed Action:  {action_summary}",
            bg=theme.BG_SURFACE_ALT,
            fg=theme.TEXT_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            wraplength=480,
            justify="left",
        ).pack(fill="x", pady=(0, 4))

        tk.Label(
            detail_card,
            text=f"Target Resource:  {target_resource}",
            bg=theme.BG_SURFACE_ALT,
            fg=theme.ACCENT_BLUE_LIGHT,
            font=theme.FONT_MONO,
            anchor="w",
            wraplength=480,
            justify="left",
        ).pack(fill="x", pady=(0, 6))

        msg = tk.Text(
            detail_card,
            wrap="word",
            height=3,
            bg=theme.BG_INPUT,
            fg=theme.TEXT_PRIMARY,
            font=theme.FONT_SMALL,
            relief="flat",
            bd=0,
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=theme.BORDER_GLASS,
        )
        msg.insert("1.0", prompt_text)
        msg.configure(state="disabled")
        msg.pack(fill="both", expand=True)

        tk.Label(
            container,
            text=f"Why Approval Is Required: {why_text}",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_SECONDARY,
            font=("Segoe UI", 8, "italic"),
            anchor="w",
            wraplength=500,
            justify="left",
        ).pack(fill="x", pady=(8, 12))

        btn_row = tk.Frame(container, bg=theme.BG_SURFACE)
        btn_row.pack(fill="x")

        btn_reject = theme.make_button(
            btn_row,
            text="✕ Reject",
            command=self._on_reject,
            bg=theme.DANGER,
            hover_bg="#DC2626",
            padx=20,
            pady=7,
        )
        btn_reject.pack(side="right", padx=(8, 0))

        btn_approve = theme.make_button(
            btn_row,
            text="✓ Approve",
            command=self._on_approve,
            bg=theme.SUCCESS,
            hover_bg="#16A34A",
            padx=20,
            pady=7,
        )
        btn_approve.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._on_reject)
        self.bind("<Escape>", lambda _e: self._on_reject())
        try:
            self.grab_set()
        except Exception:
            pass
        try:
            btn_reject.focus_set()
        except Exception:
            pass

    @staticmethod
    def _parse_prompt_details(prompt_text: str) -> tuple[str, str, str]:
        lower = prompt_text.lower()
        if "delete" in lower:
            action = "Delete Local File"
            why = "File deletion permanently removes data on disk and cannot be undone automatically."
        elif "overwrite" in lower or "write" in lower:
            action = "Modify / Overwrite File"
            why = "Overwriting replaces existing file contents and requires single-use user consent."
        elif "launch" in lower or "open" in lower:
            action = "Open Local Application"
            why = "Launching external desktop processes requires explicit permission."
        else:
            action = "Protected System Action"
            why = "Approving issues a single-use cryptographic token bound to this exact operation and resource."

        target = "See details below"
        import re as _re
        match = _re.search(r"['\"]([^'\"]+)['\"]", prompt_text)
        if match:
            target = match.group(1)
        return action, target, why

    def _on_approve(self) -> None:
        self.approved = True
        self.destroy()

    def _on_reject(self) -> None:
        self.approved = False
        self.destroy()


class HistoryModal(tk.Toplevel):
    """Audit version history viewer for verified knowledge facts."""

    def __init__(self, parent: tk.Misc, ke: KnowledgeEngine):
        super().__init__(parent)
        self.title("Audit Version History")
        self.geometry("820x460")
        self.configure(bg=theme.BG_APP)

        header = tk.Frame(self, bg=theme.BG_APP)
        header.pack(fill="x", padx=16, pady=(14, 6))
        tk.Label(header, text="📜 Fact Audit Version History", bg=theme.BG_APP, fg=theme.TEXT_PRIMARY, font=theme.FONT_H2).pack(side="left")

        card = theme.make_glass_card(self, padx=10, pady=10)
        card.pack(fill="both", expand=True, padx=16, pady=(4, 16))

        cols = ("Time", "Version", "Entity", "Attribute", "Old Value", "New Value", "Source")
        tree = ttk.Treeview(card, columns=cols, show="headings", style="Dark.Treeview")
        for col in cols:
            tree.heading(col, text=col)
            tree.column(col, width=105)
        tree.column("Time", width=145)
        tree.column("Version", width=65)

        for r in ke.get_history():
            tree.insert(
                "",
                "end",
                values=(
                    r.timestamp[:19],
                    f"v{r.version}",
                    r.entity,
                    r.attribute,
                    r.old_value or "(Initial)",
                    r.new_value,
                    r.source,
                ),
            )

        scroll = ttk.Scrollbar(card, orient="vertical", command=tree.yview, style="Dark.Vertical.TScrollbar")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")


class ReviewQueueModal(tk.Toplevel):
    """Conflict review queue viewer with real Accept / Reject resolution actions."""

    def __init__(self, parent: tk.Misc, ke: KnowledgeEngine, on_updated: Optional[Callable[[], None]] = None):
        super().__init__(parent)
        self.ke = ke
        self.on_updated = on_updated
        self.title("Conflict Review Queue")
        self.geometry("780x440")
        self.configure(bg=theme.BG_APP)

        tk.Label(self, text="⚖️ Pending Knowledge Conflicts", bg=theme.BG_APP, fg=theme.TEXT_PRIMARY, font=theme.FONT_H2).pack(
            anchor="w", padx=16, pady=(14, 6)
        )

        card = theme.make_glass_card(self, padx=10, pady=10)
        card.pack(fill="both", expand=True, padx=16, pady=6)

        cols = ("ID", "Entity", "Attribute", "Current", "Incoming", "Reason")
        self.tree = ttk.Treeview(card, columns=cols, show="headings", style="Dark.Treeview")
        for col in cols:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=120)
        self.tree.column("ID", width=50)
        self.tree.column("Reason", width=210)

        scroll = ttk.Scrollbar(card, orient="vertical", command=self.tree.yview, style="Dark.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.empty_lbl = tk.Label(self, text="", bg=theme.BG_APP, fg=theme.SUCCESS, font=theme.FONT_BODY)
        self.empty_lbl.pack(anchor="w", padx=16)

        btn_row = tk.Frame(self, bg=theme.BG_APP)
        btn_row.pack(fill="x", padx=16, pady=(4, 14))
        theme.make_button(btn_row, "✓ Accept Incoming", lambda: self._resolve(True), bg=theme.SUCCESS, hover_bg="#059669").pack(
            side="left", padx=(0, 8)
        )
        theme.make_button(btn_row, "✕ Reject Incoming", lambda: self._resolve(False), bg=theme.DANGER, hover_bg="#dc2626").pack(
            side="left", padx=(0, 8)
        )
        theme.make_button(btn_row, "🔄 Refresh", self.refresh, bg=theme.BG_SURFACE_ALT).pack(side="right")

        self.refresh()

    def refresh(self) -> None:
        for row_id in self.tree.get_children():
            self.tree.delete(row_id)
        items = self.ke.get_review_queue(status="PENDING")
        for it in items:
            self.tree.insert("", "end", values=(it.id, it.entity, it.attribute, it.current_value, it.incoming_value, it.conflict_reason))
        self.empty_lbl.configure(text="✓ No pending conflicts in review queue." if not items else f"{len(items)} pending conflict(s).")

    def _resolve(self, accept: bool) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Select Conflict", "Select a conflict row first.", parent=self)
            return
        item_id = int(self.tree.item(sel[0])["values"][0])
        self.ke.resolve_review(item_id, accept_incoming=accept, notes="Resolved from Desktop GUI")
        self.refresh()
        if self.on_updated:
            self.on_updated()


class AddFactModal(tk.Toplevel):
    """Modal dialog for adding a verified knowledge fact directly."""

    def __init__(self, parent: tk.Misc, ke: KnowledgeEngine, on_saved: Optional[Callable[[str, str, str, str], None]] = None):
        super().__init__(parent)
        self.ke = ke
        self.on_saved = on_saved
        self.title("Add Verified Fact")
        self.geometry("460x430")
        self.configure(bg=theme.BG_APP)
        self.resizable(False, False)

        card = theme.make_glass_card(self, padx=20, pady=16)
        card.pack(fill="both", expand=True, padx=14, pady=14)

        tk.Label(card, text="➕ Add Verified Knowledge Fact", bg=theme.BG_SURFACE, fg=theme.ACCENT_PURPLE_LIGHT, font=theme.FONT_H2).pack(
            anchor="w", pady=(0, 12)
        )

        fields = [
            ("Entity (e.g. User, College):", "entity"),
            ("Attribute (e.g. name, location):", "attribute"),
            ("Value (e.g. Alex, Pune):", "value"),
            ("Source:", "source"),
            ("Category:", "category"),
        ]
        entries: dict[str, tk.Entry] = {}
        for label_text, key in fields:
            tk.Label(card, text=label_text, bg=theme.BG_SURFACE, fg=theme.TEXT_SECONDARY, font=theme.FONT_SMALL, anchor="w").pack(
                fill="x", pady=(4, 2)
            )
            ent = tk.Entry(
                card,
                bg=theme.BG_INPUT,
                fg=theme.TEXT_PRIMARY,
                insertbackground=theme.TEXT_PRIMARY,
                relief="flat",
                highlightthickness=1,
                highlightbackground=theme.BORDER_GLASS,
                highlightcolor=theme.BORDER_FOCUS,
                font=theme.FONT_BODY,
            )
            ent.pack(fill="x", ipady=4)
            entries[key] = ent

        entries["source"].insert(0, "User Manual Entry")
        entries["category"].insert(0, "general")

        def _save() -> None:
            entity = entries["entity"].get().strip()
            attr = entries["attribute"].get().strip()
            val = entries["value"].get().strip()
            source = entries["source"].get().strip() or "User Manual Entry"
            cat = entries["category"].get().strip() or "general"
            if not entity or not attr or not val:
                messagebox.showerror("Validation Error", "Entity, Attribute, and Value are required.", parent=self)
                return

            incoming = Fact(
                entity=entity,
                attribute=attr,
                value=val,
                source=source,
                source_priority=80,
                category=cat,
                confidence=1.0,
            )
            action, reason = self.ke.apply_incoming_fact(incoming)
            if self.on_saved:
                self.on_saved(entity, attr, val, f"{action.value}: {reason}")
            messagebox.showinfo("Fact Saved", f"Saved: {entity} -> {attr} = {val}", parent=self)
            self.destroy()

        theme.make_button(card, "💾 Save Fact", _save, bg=theme.ACCENT_PURPLE, padx=14, pady=7).pack(fill="x", pady=(16, 0))


class ImportKnowledgeModal(tk.Toplevel):
    """Modal dialog to import JSON knowledge feeds or reload seed knowledge."""

    def __init__(
        self,
        parent: tk.Misc,
        ke: KnowledgeEngine,
        seed_path: Path,
        on_imported: Optional[Callable[[int, str], None]] = None,
    ):
        super().__init__(parent)
        self.ke = ke
        self.seed_path = seed_path
        self.on_imported = on_imported
        self.title("Import Knowledge Feed")
        self.geometry("490x290")
        self.configure(bg=theme.BG_APP)
        self.resizable(False, False)

        card = theme.make_glass_card(self, padx=22, pady=18)
        card.pack(fill="both", expand=True, padx=14, pady=14)

        tk.Label(card, text="📥 Import Knowledge Facts", bg=theme.BG_SURFACE, fg=theme.ACCENT_BLUE_LIGHT, font=theme.FONT_H2).pack(
            anchor="w", pady=(0, 6)
        )
        tk.Label(
            card,
            text="Load verified facts from seed_knowledge.json or a custom JSON file into local SQLite.",
            bg=theme.BG_SURFACE,
            fg=theme.TEXT_MUTED,
            font=theme.FONT_SMALL,
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(0, 16))

        def _import_path(path: Path) -> None:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            facts_list = data if isinstance(data, list) else data.get("facts", [])
            count = 0
            for item in facts_list:
                fact = Fact(
                    entity=item["entity"],
                    attribute=item["attribute"],
                    value=item["value"],
                    source=item.get("source", "JSON Import"),
                    source_priority=item.get("source_priority", 60),
                    category=item.get("category", "general"),
                    confidence=item.get("confidence", 1.0),
                )
                self.ke.apply_incoming_fact(fact)
                count += 1
            if self.on_imported:
                self.on_imported(count, path.name)
            messagebox.showinfo("Import Complete", f"Imported {count} facts from {path.name}.", parent=self)
            self.destroy()

        def _load_seed() -> None:
            if not self.seed_path.exists():
                messagebox.showerror("File Not Found", f"Seed file not found at {self.seed_path}", parent=self)
                return
            try:
                _import_path(self.seed_path)
            except Exception as e:
                messagebox.showerror("Import Error", str(e), parent=self)

        def _browse() -> None:
            file_path = filedialog.askopenfilename(
                parent=self,
                title="Select Knowledge JSON File",
                filetypes=[("JSON Files", "*.json"), ("All Files", "*.*")],
            )
            if file_path:
                try:
                    _import_path(Path(file_path))
                except Exception as e:
                    messagebox.showerror("Import Error", str(e), parent=self)

        theme.make_button(card, "📦 Reload Seed Knowledge (seed_knowledge.json)", _load_seed, bg=theme.ACCENT_BLUE, pady=9).pack(
            fill="x", pady=(0, 10)
        )
        theme.make_button(card, "📂 Browse Custom JSON File...", _browse, bg=theme.BG_SURFACE_ALT, pady=9).pack(fill="x")
