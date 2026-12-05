"""PyWebView Desktop Application Host for OfflineMind Nebula UI."""

from __future__ import annotations
import logging
from pathlib import Path
import sys
from typing import Optional

from offlinemind.config import BASE_DIR
from offlinemind.ui.webview_api import OfflineMindWebAPI

logger = logging.getLogger(__name__)

FRONTEND_DIR = BASE_DIR / "frontend"


def get_frontend_entry() -> Path:
    """Returns the resolved path to frontend/index.html."""
    return FRONTEND_DIR / "index.html"


def _restrict_external_navigation(window: object) -> None:
    """Prevents top-level navigation to external internet origins."""
    try:
        current = window.get_current_url() or ""  # type: ignore[attr-defined]
        if current and not (
            current.startswith("http://127.0.0.1")
            or current.startswith("http://localhost")
            or current.startswith("file://")
        ):
            logger.warning("Blocked external navigation attempt: %s", current)
            window.load_url(str(get_frontend_entry()))  # type: ignore[attr-defined]
    except Exception:
        pass


def main(debug: bool = False, on_ready=None) -> Optional[OfflineMindWebAPI]:
    """Launches OfflineMind inside a native Windows EdgeWebView2 PyWebView window."""
    try:
        import webview
    except ImportError as exc:
        logger.warning("pywebview unavailable (%s); falling back to legacy Tkinter GUI.", exc)
        from offlinemind.ui.gui_app import main as legacy_main
        legacy_main()
        return None

    index_path = get_frontend_entry()
    if not index_path.is_file():
        raise FileNotFoundError(f"Nebula frontend entry point not found: {index_path}")

    print("\n" + "=" * 65, flush=True)
    print("       OfflineMind Nebula — Local Personal AI Workspace", flush=True)
    print("=" * 65, flush=True)
    print("  [*] Initializing local AI engine, RAG store, and Nebula UI...", flush=True)

    api = OfflineMindWebAPI()
    window = webview.create_window(
        title="OfflineMind — Personal Offline AI Assistant",
        url=str(index_path),
        js_api=api,
        width=1240,
        height=800,
        min_size=(960, 640),
        resizable=True,
        background_color="#080B18",
        text_select=True,
    )
    if window is None:
        api._shutdown()
        raise RuntimeError("PyWebView failed to create desktop window.")

    api._attach_window(window)
    window.events.closing += lambda: api._shutdown()
    window.events.loaded += lambda: _restrict_external_navigation(window)

    def _startup_hook(win) -> None:
        try:
            api._emit("status_update", api._collect_header_status())
        except Exception:
            pass
        if on_ready is not None:
            on_ready(win, api)

    print("  [+] Launching OfflineMind Nebula desktop window...", flush=True)
    try:
        webview.start(
            func=_startup_hook,
            args=(window,),
            http_server=True,
            private_mode=True,
            debug=debug,
        )
    finally:
        api._shutdown()
    return api


if __name__ == "__main__":
    main(debug="--debug" in sys.argv)
