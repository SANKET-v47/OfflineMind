"""OfflineMind Desktop GUI Entry Point (PyWebView Nebula default with Tkinter fallback)."""

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR / "src"))
sys.path.insert(0, str(BASE_DIR))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def main() -> None:
    use_legacy = "--legacy" in sys.argv or os.getenv("OFFLINEMIND_LEGACY_GUI", "").lower() in ("1", "true", "yes")
    if use_legacy:
        from offlinemind.ui.gui_app import main as legacy_main
        legacy_main()
        return

    try:
        import webview  # noqa: F401
        from offlinemind.ui.webview_app import main as nebula_main
        nebula_main(debug="--debug" in sys.argv)
    except Exception as exc:
        print(f"[WARNING] PyWebView Nebula UI could not start ({exc}); falling back to legacy Tkinter GUI.", flush=True)
        from offlinemind.ui.gui_app import main as legacy_main
        legacy_main()


if __name__ == "__main__":
    main()
