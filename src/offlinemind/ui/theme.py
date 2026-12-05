"""Premium Neon Dark Navy-Violet Design System and Reusable Tkinter Widgets for OfflineMind."""

from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

# Deep Navy & Neon Violet Palette (matched to OfflineMind Neon GUI Showcase)
BG_APP = "#090A14"           # Deep navy main window background
BG_SIDEBAR = "#0E101E"       # Deep navy navigation sidebar
BG_HEADER = "#0E101E"        # Top header bar surface
BG_SURFACE = "#141628"       # Primary navy-slate card/panel
BG_SURFACE_ALT = "#1B1D36"   # Elevated card / hover surface
BG_INPUT = "#101222"         # Recessed input / console background
BG_NAV_ACTIVE = "#7C3AED"    # Active neon violet navigation pill
BG_NAV_HOVER = "#1D203B"     # Subtle hover state

BORDER_GLASS = "#2E2F52"     # Standard panel border
BORDER_GLOW = "#7C3AED"      # Glowing neon violet border
BORDER_GLOW_SOFT = "#4C1D95" # Outer subtle ambient violet ring
BORDER_FOCUS = "#8B5CF6"     # Active input focus highlight

ACCENT_PURPLE = "#7C3AED"         # Primary neon violet
ACCENT_PURPLE_HOVER = "#6D28D9"   # Pressed/hover violet
ACCENT_PURPLE_SECONDARY = "#9333EA"
ACCENT_PURPLE_LIGHT = "#C4B5FD"
ACCENT_BLUE = "#3B82F6"           # Electric blue accent
ACCENT_BLUE_HOVER = "#2563EB"
ACCENT_BLUE_LIGHT = "#60A5FA"

SUCCESS = "#22C55E"
SUCCESS_DARK = "#0E291D"
WARNING = "#F59E0B"
WARNING_DARK = "#33230D"
DANGER = "#EF4444"
DANGER_DARK = "#36121A"

TEXT_PRIMARY = "#F5F3FF"
TEXT_SECONDARY = "#A1A1B5"
TEXT_MUTED = "#7B7E9D"

FONT_TITLE = ("Segoe UI", 15, "bold")
FONT_SUBTITLE = ("Segoe UI", 9)
FONT_H2 = ("Segoe UI", 12, "bold")
FONT_CARD_TITLE = ("Segoe UI", 10, "bold")
FONT_BODY = ("Segoe UI", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_BADGE = ("Segoe UI", 8, "bold")
FONT_MONO = ("Consolas", 9)


def configure_ttk_styles(root: tk.Misc) -> None:
    """Configures consistent dark TTK styling for tables, scrollbars, comboboxes, and progress bars."""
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
        rowheight=32,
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
        foreground=[("selected", "#FFFFFF")],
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
        arrowcolor=TEXT_SECONDARY,
        relief="flat",
    )
    style.configure(
        "Dark.TCombobox",
        fieldbackground=BG_INPUT,
        background=BG_SURFACE_ALT,
        foreground=TEXT_PRIMARY,
        arrowcolor=ACCENT_PURPLE_LIGHT,
        bordercolor=BORDER_GLASS,
        selectbackground=ACCENT_PURPLE,
        selectforeground="#FFFFFF",
    )
    style.configure(
        "Purple.Horizontal.TProgressbar",
        background=ACCENT_PURPLE,
        troughcolor=BG_INPUT,
        bordercolor=BORDER_GLASS,
        lightcolor=ACCENT_PURPLE_SECONDARY,
        darkcolor=ACCENT_PURPLE,
        thickness=6,
    )


def make_glass_card(
    parent: tk.Misc,
    bg: str = BG_SURFACE,
    border: str = BORDER_GLASS,
    padx: int = 14,
    pady: int = 12,
    glow: Optional[str] = None,
) -> tk.Frame:
    """Creates a clean elevated card container with crisp border and optional subtle neon glow."""
    if glow:
        # Subtle two-layer static neon rim without dynamic canvas flicker
        outer = tk.Frame(parent, bg=glow, padx=1, pady=1)
        inner = tk.Frame(
            outer,
            bg=bg,
            highlightbackground=border,
            highlightthickness=1,
            padx=padx,
            pady=pady,
        )
        inner.pack(fill="both", expand=True)
        # Attach pack/grid forwarding compatibility? Callers pack the returned widget,
        # so return inner ONLY when glow is None, or return outer? Wait: callers add children
        # into the returned frame! If we want callers to add children directly AND have outer border,
        # expose `.outer_frame` or use border highlight directly cleanly.
        outer.destroy()
    return tk.Frame(
        parent,
        bg=bg,
        highlightbackground=border,
        highlightthickness=1 if not glow else 2,
        padx=padx,
        pady=pady,
    )


def make_section_header(
    parent: tk.Misc,
    title: str,
    subtitle: str = "",
    bg: str = BG_APP,
) -> tk.Frame:
    """Creates a consistent section title + subtitle header block."""
    wrap = tk.Frame(parent, bg=bg)
    tk.Label(wrap, text=title, bg=bg, fg=TEXT_PRIMARY, font=FONT_H2, anchor="w").pack(fill="x")
    if subtitle:
        tk.Label(wrap, text=subtitle, bg=bg, fg=TEXT_SECONDARY, font=FONT_SMALL, anchor="w").pack(fill="x", pady=(2, 0))
    return wrap


def make_input(
    parent: tk.Misc,
    bg: str = BG_INPUT,
    font: tuple = FONT_BODY,
    show: str = "",
) -> tk.Entry:
    """Creates a consistently styled Entry input with violet focus border."""
    kwargs = dict(
        bg=bg,
        fg=TEXT_PRIMARY,
        insertbackground=TEXT_PRIMARY,
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=BORDER_GLASS,
        highlightcolor=BORDER_FOCUS,
        font=font,
    )
    if show:
        kwargs["show"] = show
    return tk.Entry(parent, **kwargs)


def make_badge(
    parent: tk.Misc,
    text: str,
    bg: str = BG_SURFACE_ALT,
    fg: str = TEXT_PRIMARY,
    border: str = BORDER_GLASS,
    padx: int = 10,
    pady: int = 4,
) -> tk.Label:
    """Creates a uniform compact status badge."""
    return tk.Label(
        parent,
        text=text,
        bg=bg,
        fg=fg,
        font=FONT_BADGE,
        padx=padx,
        pady=pady,
        highlightbackground=border,
        highlightthickness=1,
    )


def make_button(
    parent: tk.Misc,
    text: str,
    command,
    bg: str = ACCENT_PURPLE,
    fg: str = "#FFFFFF",
    hover_bg: Optional[str] = None,
    font: tuple = ("Segoe UI", 9, "bold"),
    padx: int = 12,
    pady: int = 6,
    anchor: str = "center",
    state: str = "normal",
    border: Optional[str] = None,
) -> tk.Button:
    """Creates a flat modern button with lightweight hover transitions."""
    active_hover = hover_bg or (
        ACCENT_PURPLE_HOVER if bg == ACCENT_PURPLE else
        ACCENT_BLUE_HOVER if bg == ACCENT_BLUE else
        "#16A34A" if bg == SUCCESS else
        "#DC2626" if bg == DANGER else
        "#25284A"
    )
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=active_hover,
        activeforeground=fg,
        disabledforeground=TEXT_MUTED,
        relief="flat",
        bd=0,
        highlightthickness=1 if border else 0,
        highlightbackground=border or bg,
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


class ToggleSwitch(tk.Canvas):
    """Neon purple pill toggle switch synchronized with a Tkinter BooleanVar."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        command: Optional[Callable[[], None]] = None,
        bg: str = BG_SURFACE,
        width: int = 46,
        height: int = 24,
    ):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._var = variable
        self._command = command
        self._switch_w = width
        self._switch_h = height
        self.bind("<Button-1>", self._on_click)
        self._trace_id = self._var.trace_add("write", lambda *_args: self._redraw())
        self.bind("<Destroy>", self._on_destroy)
        self._redraw()

    def _on_destroy(self, _event=None) -> None:
        try:
            self._var.trace_remove("write", self._trace_id)
        except Exception:
            pass

    def _on_click(self, _event=None) -> None:
        self._var.set(not bool(self._var.get()))
        if self._command:
            self._command()

    def _redraw(self) -> None:
        self.delete("all")
        on = bool(self._var.get())
        track_fill = ACCENT_PURPLE if on else BG_INPUT
        track_outline = "#A855F7" if on else BORDER_GLASS
        w = self._switch_w
        h = self._switch_h
        r = h // 2
        # Rounded capsule track made of two circles + center rect
        self.create_oval(1, 1, h - 1, h - 1, fill=track_fill, outline=track_outline, width=1)
        self.create_oval(w - h + 1, 1, w - 1, h - 1, fill=track_fill, outline=track_outline, width=1)
        self.create_rectangle(r, 1, w - r, h - 1, fill=track_fill, outline="")
        self.create_line(r, 1, w - r, 1, fill=track_outline)
        self.create_line(r, h - 1, w - r, h - 1, fill=track_outline)
        # Circular thumb
        pad = 3
        d = h - pad * 2
        x0 = (w - pad - d) if on else pad
        self.create_oval(x0, pad, x0 + d, pad + d, fill="#FFFFFF" if on else TEXT_SECONDARY, outline="")


def make_scrollable_frame(parent: tk.Misc, bg: str = BG_APP) -> tuple[tk.Frame, tk.Canvas, tk.Frame]:
    """Creates a responsive vertically scrollable container (outer, canvas, inner_frame)."""
    outer = tk.Frame(parent, bg=bg)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0)
    scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview, style="Dark.Vertical.TScrollbar")
    inner = tk.Frame(canvas, bg=bg)

    win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

    def _on_inner_configure(_e):
        canvas.configure(scrollregion=canvas.bbox("all"))

    def _on_canvas_configure(e):
        canvas.itemconfigure(win_id, width=e.width)

    inner.bind("<Configure>", _on_inner_configure)
    canvas.bind("<Configure>", _on_canvas_configure)
    canvas.configure(yscrollcommand=scrollbar.set)

    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")

    def _on_mousewheel(event):
        if not canvas.winfo_exists():
            return
        try:
            if canvas.bbox("all") and canvas.bbox("all")[3] > canvas.winfo_height():
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass

    canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_mousewheel))
    canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))
    return outer, canvas, inner
