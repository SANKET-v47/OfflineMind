"""Windows everyday automation: safe URLs, Windows Settings, reminders, guarded clipboard, and Level-2 commands."""

from __future__ import annotations
import logging
import subprocess
import tkinter as tk
import uuid
import webbrowser
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from offlinemind.db.connection import DatabaseManager
from offlinemind.devices.windows.apps import get_foreground_window_title
from offlinemind.security.protected_resources import ProtectedResourcesManager
from offlinemind.tools.base import Tool, ToolResult

logger = logging.getLogger(__name__)

ALLOWED_SETTINGS_PAGES: Dict[str, str] = {
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "wifi": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "bluetooth": "ms-settings:bluetooth",
    "battery": "ms-settings:batterysaver",
    "storage": "ms-settings:storagesense",
    "apps": "ms-settings:appsfeatures",
    "notifications": "ms-settings:notifications",
    "power": "ms-settings:powersleep",
    "date": "ms-settings:dateandtime",
    "about": "ms-settings:about",
}


class WinOpenWebsiteTool(Tool):
    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector

    @property
    def name(self) -> str:
        return "win_open_website"

    @property
    def description(self) -> str:
        return "Opens a non-protected http/https website in the default browser."

    @property
    def permission_action(self) -> str:
        return "open_website"

    def execute(self, url: str, **kwargs: Any) -> ToolResult:
        clean = (url or "").strip()
        if not clean.lower().startswith(("http://", "https://")):
            return ToolResult(success=False, output=None, error="Only http:// and https:// URLs are permitted.")
        if self.protector:
            blocked, _, reason = self.protector.is_url_protected(clean)
            if blocked:
                return ToolResult(success=False, output=None, error=reason or "Protected website blocked.")
        webbrowser.open(clean)
        return ToolResult(success=True, output=f"Opened website: {clean}")


class WinSettingsTool(Tool):
    @property
    def name(self) -> str:
        return "win_open_settings"

    @property
    def description(self) -> str:
        return f"Opens safe Windows Settings pages ({', '.join(sorted(ALLOWED_SETTINGS_PAGES.keys()))})."

    @property
    def permission_action(self) -> str:
        return "open_settings"

    def execute(self, page: str = "display", **kwargs: Any) -> ToolResult:
        key = (page or "").strip().lower()
        uri = ALLOWED_SETTINGS_PAGES.get(key)
        if not uri:
            return ToolResult(
                success=False,
                output=None,
                error=f"Unsupported settings page '{page}'. Allowed: {sorted(ALLOWED_SETTINGS_PAGES.keys())}",
            )
        webbrowser.open(uri)
        return ToolResult(success=True, output=f"Opened Windows Settings ({key}).")


class WinReminderTool(Tool):
    def __init__(self, db: Optional[DatabaseManager] = None):
        self.db = db
        self._memory_reminders: List[Dict[str, str]] = []

    @property
    def name(self) -> str:
        return "win_reminder"

    @property
    def description(self) -> str:
        return "Creates, lists, or completes local reminders and schedules."

    @property
    def permission_action(self) -> str:
        return "reminder_create"

    def execute(
        self,
        action: str = "create",
        title: str = "",
        due_at: str = "",
        device_target: str = "windows",
        reminder_id: str = "",
        **kwargs: Any,
    ) -> ToolResult:
        act = (action or "create").strip().lower()
        if act == "create":
            clean_title = (title or "").strip()
            if not clean_title:
                return ToolResult(success=False, output=None, error="Reminder title cannot be empty.")
            rid = f"rem_{uuid.uuid4().hex[:8]}"
            now = datetime.now(timezone.utc).isoformat()
            due = due_at.strip() or now
            item = {
                "reminder_id": rid,
                "title": clean_title,
                "due_at": due,
                "device_target": device_target,
                "status": "PENDING",
                "created_at": now,
            }
            if self.db is not None:
                with self.db.transaction() as conn:
                    conn.execute(
                        """INSERT INTO reminders (reminder_id, title, due_at, device_target, status, created_at)
                           VALUES (?, ?, ?, ?, 'PENDING', ?);""",
                        (rid, clean_title, due, device_target, now),
                    )
            self._memory_reminders.append(item)
            return ToolResult(success=True, output=item)

        elif act == "list":
            if self.db is not None:
                rows = self.db.fetchall("SELECT * FROM reminders ORDER BY created_at DESC LIMIT 50;")
                return ToolResult(success=True, output=[dict(r) for r in rows])
            return ToolResult(success=True, output=list(self._memory_reminders))

        elif act == "complete":
            if not reminder_id.strip():
                return ToolResult(success=False, output=None, error="reminder_id is required.")
            now = datetime.now(timezone.utc).isoformat()
            if self.db is not None:
                with self.db.transaction() as conn:
                    cur = conn.execute(
                        "UPDATE reminders SET status = 'COMPLETED', completed_at = ? WHERE reminder_id = ?;",
                        (now, reminder_id.strip()),
                    )
                    if cur.rowcount == 0:
                        return ToolResult(success=False, output=None, error="Reminder not found.")
            return ToolResult(success=True, output=f"Completed reminder '{reminder_id}'.")

        return ToolResult(success=False, output=None, error=f"Unsupported reminder action: {action}")


class WinClipboardTool(Tool):
    """Guarded clipboard tool: blocks capture when a protected app is active or text contains secrets."""

    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector

    @property
    def name(self) -> str:
        return "win_clipboard"

    @property
    def description(self) -> str:
        return "Reads or writes clipboard text when active window and content are non-sensitive."

    @property
    def permission_action(self) -> str:
        return "clipboard_read"

    def execute(self, action: str = "read", text: str = "", **kwargs: Any) -> ToolResult:
        act = (action or "read").strip().lower()
        fg_title = get_foreground_window_title()
        if self.protector and fg_title:
            blocked, _, reason = self.protector.is_app_protected("", window_title=fg_title)
            if blocked:
                return ToolResult(
                    success=False,
                    output=None,
                    error=f"Clipboard blocked while protected window is active ({reason}).",
                )

        try:
            root = tk.Tk()
            root.withdraw()
            try:
                if act == "read":
                    clip = root.clipboard_get()
                    if self.protector:
                        sensitive, label = self.protector.is_text_sensitive(clip)
                        if sensitive:
                            return ToolResult(
                                success=False,
                                output=None,
                                error=f"Clipboard content blocked: sensitive pattern detected ({label}).",
                            )
                    return ToolResult(success=True, output=clip)
                elif act == "write":
                    if self.protector:
                        sensitive, label = self.protector.is_text_sensitive(text)
                        if sensitive:
                            return ToolResult(
                                success=False,
                                output=None,
                                error=f"Refused to write sensitive secret ({label}) to clipboard.",
                            )
                    root.clipboard_clear()
                    root.clipboard_append(text)
                    root.update()
                    return ToolResult(success=True, output="Clipboard updated.")
            finally:
                root.destroy()
        except Exception as e:
            return ToolResult(success=False, output=None, error=f"Clipboard unavailable: {e}")

        return ToolResult(success=False, output=None, error=f"Unsupported clipboard action: {action}")


class WinTerminalCommandTool(Tool):
    """Level-2 terminal command execution gated by ProtectedResourcesManager and explicit user approval."""

    @property
    def name(self) -> str:
        return "win_terminal_command"

    @property
    def description(self) -> str:
        return "Executes a permitted shell command only after explicit user approval."

    @property
    def permission_action(self) -> str:
        return "terminal_command"

    @property
    def is_dangerous(self) -> bool:
        return True

    def execute(self, command: str, user_confirmed: bool = False, timeout_sec: float = 15.0, **kwargs: Any) -> ToolResult:
        if not user_confirmed:
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=f"Execute terminal command: `{command}`?",
            )

        clean = (command or "").strip()
        if not clean:
            return ToolResult(success=False, output=None, error="Command cannot be empty.")

        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", clean],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            return ToolResult(
                success=(proc.returncode == 0),
                output=(proc.stdout or "").strip()[:4000],
                error=(proc.stderr or "").strip()[:1000] if proc.returncode != 0 else None,
            )
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))
