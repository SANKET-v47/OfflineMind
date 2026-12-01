"""Windows application discovery, launching, switching, closing, and shortcut tools."""

from __future__ import annotations
import ctypes
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from offlinemind.tools.base import Tool, ToolResult

logger = logging.getLogger(__name__)

# Common safe desktop app aliases -> executables
SAFE_APP_ALIASES: Dict[str, List[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "browser": ["msedge.exe", "chrome.exe"],
    "vscode": ["code.cmd", "Code.exe"],
    "code": ["code.cmd", "Code.exe"],
    "paint": ["mspaint.exe"],
    "wordpad": ["wordpad.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "vlc": ["vlc.exe"],
    "spotify": ["Spotify.exe"],
}

CRITICAL_SYSTEM_PROCESSES = {"explorer.exe", "csrss.exe", "wininit.exe", "lsass.exe", "services.exe", "svchost.exe", "dwm.exe"}


def resolve_windows_executable(exe_name: str) -> Optional[str]:
    """Resolves a Windows executable via PATH, System32, App Paths registry, and Program Files."""
    found = shutil.which(exe_name)
    if found:
        return found
    if os.name != "nt":
        return None

    sys32 = Path(os.environ.get("WINDIR", "C:\\Windows")) / "System32" / exe_name
    if sys32.exists():
        return str(sys32)

    # Check Windows App Paths registry keys (Chrome, Edge, VS Code, etc.)
    try:
        import winreg
        subkeys = [
            f"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\{exe_name}",
            f"SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\App Paths\\{exe_name}",
        ]
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for subkey in subkeys:
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val:
                            cleaned = str(val).strip().strip('"')
                            if Path(cleaned).exists():
                                return cleaned
                except FileNotFoundError:
                    continue
    except Exception:
        pass

    # Check common Program Files / LocalAppData folders
    common_candidates = [
        Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Google" / "Chrome" / "Application" / exe_name,
        Path(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")) / "Google" / "Chrome" / "Application" / exe_name,
        Path(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / exe_name,
        Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Microsoft" / "Edge" / "Application" / exe_name,
        Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / exe_name,
    ]
    for c in common_candidates:
        if c.exists():
            return str(c)
    return None


def _discover_installed_apps() -> List[Dict[str, str]]:
    """Discovers Start Menu shortcuts and common executable paths safely."""
    discovered: Dict[str, Dict[str, str]] = {}
    start_dirs = [
        Path(os.environ.get("PROGRAMDATA", "C:\\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for sdir in start_dirs:
        if not sdir.exists():
            continue
        for lnk in sdir.rglob("*.lnk"):
            name = lnk.stem.strip()
            key = name.lower()
            if key not in discovered and "uninstall" not in key:
                discovered[key] = {"name": name, "path": str(lnk), "source": "start_menu"}
            if len(discovered) >= 300:
                break
    return sorted(discovered.values(), key=lambda x: x["name"].lower())


def get_foreground_window_title() -> str:
    """Returns the title of the active Windows foreground window (empty string on non-Windows)."""
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or ""
    except Exception:
        return ""


def _list_visible_windows() -> List[Dict[str, Any]]:
    if os.name != "nt":
        return []
    results: List[Dict[str, Any]] = []
    try:
        user32 = ctypes.windll.user32
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd, lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip()
                    if title:
                        results.append({"hwnd": int(hwnd), "title": title})
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)
    except Exception as e:
        logger.debug("Window enumeration failed: %s", e)
    return results


class WinAppSearchTool(Tool):
    @property
    def name(self) -> str:
        return "win_app_search"

    @property
    def description(self) -> str:
        return "Searches installed Windows applications in Start Menu and PATH."

    @property
    def permission_action(self) -> str:
        return "app_search"

    def execute(self, query: str = "", **kwargs: Any) -> ToolResult:
        q = (query or "").strip().lower()
        apps = _discover_installed_apps()
        for alias in SAFE_APP_ALIASES:
            if not any(alias == a["name"].lower() for a in apps):
                apps.append({"name": alias.title(), "path": SAFE_APP_ALIASES[alias][0], "source": "alias"})
        if q:
            apps = [a for a in apps if q in a["name"].lower()]
        return ToolResult(success=True, output=apps[:25])


class WinAppLaunchTool(Tool):
    @property
    def name(self) -> str:
        return "win_app_launch"

    @property
    def description(self) -> str:
        return "Launches a permitted Windows application by name or Start Menu shortcut."

    @property
    def permission_action(self) -> str:
        return "app_launch"

    def execute(self, app_name: str, **kwargs: Any) -> ToolResult:
        clean = (app_name or "").strip()
        if not clean:
            return ToolResult(success=False, output=None, error="Application name cannot be empty.")

        lower = clean.lower()
        # 1. Check alias executables
        candidates = SAFE_APP_ALIASES.get(lower, [])
        for cand in candidates:
            exe_path = resolve_windows_executable(cand)
            if exe_path:
                subprocess.Popen([exe_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return ToolResult(success=True, output=f"Launched '{clean}' via {cand}.")

        # 2. Check Start Menu shortcuts
        for app in _discover_installed_apps():
            if lower == app["name"].lower() or lower in app["name"].lower():
                shortcut = Path(app["path"])
                if shortcut.exists() and os.name == "nt":
                    os.startfile(str(shortcut))  # noqa: S606 - validated non-protected Start Menu .lnk
                    return ToolResult(success=True, output=f"Launched '{app['name']}'.")

        return ToolResult(success=False, output=None, error=f"Application '{clean}' not found in installed apps.")


class WinAppSwitchTool(Tool):
    @property
    def name(self) -> str:
        return "win_app_switch"

    @property
    def description(self) -> str:
        return "Lists open windows or brings a matching ordinary window to the foreground."

    @property
    def permission_action(self) -> str:
        return "app_switch"

    def execute(self, title_query: str = "", **kwargs: Any) -> ToolResult:
        windows = _list_visible_windows()
        q = (title_query or "").strip().lower()
        if not q:
            return ToolResult(success=True, output=[w["title"] for w in windows[:20]])

        for w in windows:
            if q in w["title"].lower():
                if os.name == "nt":
                    user32 = ctypes.windll.user32
                    user32.ShowWindow(w["hwnd"], 9)  # SW_RESTORE
                    user32.SetForegroundWindow(w["hwnd"])
                return ToolResult(success=True, output=f"Switched focus to '{w['title']}'.")
        return ToolResult(success=False, output=None, error=f"No running window matching '{title_query}'.")


class WinAppCloseTool(Tool):
    @property
    def name(self) -> str:
        return "win_app_close"

    @property
    def description(self) -> str:
        return "Closes a running non-protected Windows application (requires user confirmation)."

    @property
    def permission_action(self) -> str:
        return "app_close"

    @property
    def is_dangerous(self) -> bool:
        return True

    def execute(self, process_name: str, user_confirmed: bool = False, **kwargs: Any) -> ToolResult:
        if not user_confirmed:
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=f"Close running application '{process_name}'?",
            )

        clean = (process_name or "").strip()
        if not clean:
            return ToolResult(success=False, output=None, error="Process name cannot be empty.")
        exe = clean if clean.lower().endswith(".exe") else f"{clean}.exe"
        if exe.lower() in CRITICAL_SYSTEM_PROCESSES:
            return ToolResult(success=False, output=None, error=f"Refused to close critical OS process '{exe}'.")

        try:
            import psutil
            closed = 0
            for proc in psutil.process_iter(["name"]):
                pname = (proc.info.get("name") or "").lower()
                if pname == exe.lower() or pname == clean.lower():
                    proc.terminate()
                    closed += 1
            if closed == 0:
                return ToolResult(success=False, output=None, error=f"No running process found for '{clean}'.")
            return ToolResult(success=True, output=f"Terminated {closed} instance(s) of '{clean}'.")
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))


class WinShortcutTool(Tool):
    @property
    def name(self) -> str:
        return "win_shortcut_manage"

    @property
    def description(self) -> str:
        return "Lists or creates safe URL/app shortcuts on the user's Desktop."

    @property
    def permission_action(self) -> str:
        return "file_create"

    def execute(self, action: str = "list", shortcut_name: str = "", target_url: str = "", **kwargs: Any) -> ToolResult:
        desktop = Path.home() / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        act = (action or "list").strip().lower()
        if act == "list":
            items = [p.name for p in desktop.iterdir() if p.suffix.lower() in {".lnk", ".url"}]
            return ToolResult(success=True, output=items[:50])
        if act == "create":
            clean_name = "".join(c for c in shortcut_name if c.isalnum() or c in " _-").strip()
            if not clean_name or not target_url.strip():
                return ToolResult(success=False, output=None, error="shortcut_name and target_url are required.")
            if not target_url.lower().startswith(("http://", "https://")):
                return ToolResult(success=False, output=None, error="Only http/https URL shortcuts are supported.")
            url_file = desktop / f"{clean_name}.url"
            url_file.write_text(f"[InternetShortcut]\nURL={target_url.strip()}\n", encoding="utf-8")
            return ToolResult(success=True, output=f"Created Desktop shortcut '{url_file.name}'.")
        return ToolResult(success=False, output=None, error=f"Unsupported shortcut action: {action}")
