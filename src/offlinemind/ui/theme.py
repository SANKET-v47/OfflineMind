"""Modern Dark Purple-Blue Glassmorphic Theme and Reusable UI Helpers for OfflineMind."""

from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from typing import Optional

# Palette inspired by modern dark purple/blue desktop glassmorphism
BG_APP = "#0b0914"          # Deep obsidian-violet window background
BG_SIDEBAR = "#120f24"      # Elevated navigation rail
BG_HEADER = "#141029"       # Top header surface
BG_SURFACE = "#191534"      # Primary glass card fill
BG_SURFACE_ALT = "#221d46"  # Hover / secondary card surface
BG_INPUT = "#1e193b"        # Entry / text input background
BG_NAV_ACTIVE = "#5b21b6"   # Active sidebar item fill
BG_NAV_HOVER = "#261f4d"    # Sidebar hover fill

BORDER_GLASS = "#362d66"    # Subtle translucent-look violet border
BORDER_FOCUS = "#7c3aed"    # Active focus highlight

ACCENT_PURPLE = "#7c3aed"
ACCENT_PURPLE_HOVER = "#6d28d9"
ACCENT_PURPLE_LIGHT = "#c4b5fd"
ACCENT_BLUE = "#3b82f6"
ACCENT_BLUE_HOVER = "#2563eb"
ACCENT_BLUE_LIGHT = "#93c5fd"

SUCCESS = "#10b981"
SUCCESS_DARK = "#064e3b"
WARNING = "#f59e0b"
WARNING_DARK = "#451a03"
DANGER = "#ef4444"
DANGER_DARK = "#450a0a"

TEXT_PRIMARY = "#f1f5f9"
TEXT_SECONDARY = "#cbd5e1"
TEXT_MUTED = "#94a3b8"

FONT_TITLE = ("Segoe UI", 15, "bold")
FONT_SUBTITLE = ("Segoe UI", 9)
FONT_H2 = ("Segoe UI", 12, "bold")
FONT_CARD_TITLE = ("Segoe UI", 10, "bold")
FONT_BODY = ("Segoe UI", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_BADGE = ("Segoe UI", 8, "bold")
FONT_MONO = ("Consolas", 9)


def configure_ttk_styles(root: tk.Misc) -> None:
    """Configures dark purple-blue TTK widget styling."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.configure("App.TFrame", background=BG_APP)
    style.configure("Sidebar.TFrame", background=BG_SIDEBAR)
    style.configure("Surface.TFrame", background=BG_SURFACE)

    style.configure(
        "Dark.Treeview",
        background=BG_SURFACE,
        foreground=TEXT_PRIMARY,
        fieldbackground=BG_SURFACE,
        bordercolor=BORDER_GLASS,
        rowheight=26,
        font=FONT_SMALL,
    )
    style.configure(
        "Dark.Treeview.Heading",
        background=BG_SURFACE_ALT,
        foreground=ACCENT_PURPLE_LIGHT,
        bordercolor=BORDER_GLASS,
        relief="flat",
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Dark.Treeview",
        background=[("selected", ACCENT_PURPLE)],
        foreground=[("selected", "#ffffff")],
    )
    style.map(
        "Dark.Treeview.Heading",
        background=[("active", BG_NAV_HOVER)],
    )

    style.configure(
        "Dark.Vertical.TScrollbar",
        background=BG_SURFACE_ALT,
        troughcolor=BG_APP,
        bordercolor=BG_APP,
        arrowcolor=TEXT_MUTED,
        relief="flat",
    )
    style.configure(
        "Dark.TCombobox",
        fieldbackground=BG_INPUT,
        background=BG_SURFACE_ALT,
        foreground=TEXT_PRIMARY,
        arrowcolor=ACCENT_PURPLE_LIGHT,
        bordercolor=BORDER_GLASS,
    )


def make_glass_card(
    parent: tk.Misc,
    bg: str = BG_SURFACE,
    border: str = BORDER_GLASS,
    padx: int = 14,
    pady: int = 12,
) -> tk.Frame:
    """Creates a clean glassmorphic-inspired dark card container."""
    return tk.Frame(
        parent,
        bg=bg,
        highlightbackground=border,
        highlightthickness=1,
        padx=padx,
        pady=pady,
    )


def make_button(
    parent: tk.Misc,
    text: str,
    command,
    bg: str = ACCENT_PURPLE,
    fg: str = "#ffffff",
    hover_bg: Optional[str] = None,
    font: tuple = ("Segoe UI", 9, "bold"),
    padx: int = 12,
    pady: int = 6,
    anchor: str = "center",
    state: str = "normal",
) -> tk.Button:
    """Creates a flat modern button with lightweight hover transitions."""
    active_hover = hover_bg or (
        ACCENT_PURPLE_HOVER if bg == ACCENT_PURPLE else
        ACCENT_BLUE_HOVER if bg == ACCENT_BLUE else
        BG_NAV_HOVER
    )
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=active_hover,
        activeforeground=fg,
        relief="flat",
        bd=0,
        cursor="hand2",
        font=font,
        padx=padx,
        pady=pady,
        anchor=anchor,
        state=state,
    )
    btn._base_bg = bg  # type: ignore[attr-defined]
    btn._hover_bg = active_hover  # type: ignore[attr-defined]

    def _on_enter(_e):
        if str(btn.cget("state")) == "normal":
            btn.configure(bg=btn._hover_bg)  # type: ignore[attr-defined]

    def _on_leave(_e):
        btn.configure(bg=btn._base_bg)  # type: ignore[attr-defined]

    btn.bind("<Enter>", _on_enter)
    btn.bind("<Leave>", _on_leave)
    return btn
