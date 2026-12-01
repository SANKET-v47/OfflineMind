"""Three-Tier Permission Manager (AUTO, ASK_BEFORE_ACTION, BLOCKED)."""

from __future__ import annotations
import enum
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from offlinemind.db.connection import DatabaseManager

logger = logging.getLogger(__name__)


class PermissionLevel(str, enum.Enum):
    AUTO = "AUTO"
    ASK_BEFORE_ACTION = "ASK_BEFORE_ACTION"
    BLOCKED = "BLOCKED"


# Actions permanently locked to Level 3 BLOCKED (cannot be overridden by user approval)
IMMUTABLE_BLOCKED_ACTIONS = {
    "banking_payment",
    "auth_secrets",
    "confidential_access",
    "security_bypass",
    "unauthorized_surveillance",
}

DEFAULT_PERMISSION_POLICIES: Dict[str, Tuple[PermissionLevel, str, str]] = {
    # Level 1 — AUTO
    "app_launch": (PermissionLevel.AUTO, "windows_apps", "Launch ordinary non-protected applications"),
    "app_switch": (PermissionLevel.AUTO, "windows_apps", "Switch between running ordinary windows"),
    "app_search": (PermissionLevel.AUTO, "windows_apps", "Search installed applications"),
    "file_browse": (PermissionLevel.AUTO, "windows_files", "Browse permitted folders"),
    "file_search": (PermissionLevel.AUTO, "windows_files", "Search files in permitted folders"),
    "file_read": (PermissionLevel.AUTO, "windows_files", "Read non-confidential documents"),
    "file_create": (PermissionLevel.AUTO, "windows_files", "Create non-destructive files/folders in permitted roots"),
    "file_organize": (PermissionLevel.AUTO, "windows_files", "Organize/move/rename files in permitted roots"),
    "system_info": (PermissionLevel.AUTO, "system", "Read CPU, RAM, disk, battery, network, time"),
    "process_list": (PermissionLevel.AUTO, "system", "Inspect running non-sensitive process list"),
    "note_create": (PermissionLevel.AUTO, "productivity", "Create local notes"),
    "reminder_create": (PermissionLevel.AUTO, "productivity", "Create reminders and schedules"),
    "calculator": (PermissionLevel.AUTO, "productivity", "Evaluate safe mathematical expressions"),
    "open_website": (PermissionLevel.AUTO, "automation", "Open non-blocked websites"),
    "open_settings": (PermissionLevel.AUTO, "automation", "Open Windows/Android settings screens"),
    "clipboard_read": (PermissionLevel.AUTO, "automation", "Read clipboard when foreground app is safe"),
    "clipboard_write": (PermissionLevel.AUTO, "automation", "Write safe text to clipboard"),
    "android_app_launch": (PermissionLevel.AUTO, "android", "Launch ordinary apps on paired Android device"),
    "android_status": (PermissionLevel.AUTO, "android", "Read Android battery and device status"),
    "android_notify": (PermissionLevel.AUTO, "android", "Display notification on paired Android device"),
    "android_file_search": (PermissionLevel.AUTO, "android", "Search user-granted SAF folders on Android"),
    "android_settings": (PermissionLevel.AUTO, "android", "Open Android settings screen"),
    "android_tts_stt": (PermissionLevel.AUTO, "android", "Speak text or transcribe voice via Android"),

    # Level 2 — ASK BEFORE ACTION
    "file_delete": (PermissionLevel.ASK_BEFORE_ACTION, "windows_files", "Delete files or folders"),
    "file_overwrite": (PermissionLevel.ASK_BEFORE_ACTION, "windows_files", "Overwrite existing files"),
    "app_close": (PermissionLevel.ASK_BEFORE_ACTION, "windows_apps", "Force-close running applications"),
    "app_install": (PermissionLevel.ASK_BEFORE_ACTION, "windows_apps", "Install or uninstall software"),
    "system_settings_change": (PermissionLevel.ASK_BEFORE_ACTION, "system", "Modify important system settings"),
    "terminal_command": (PermissionLevel.ASK_BEFORE_ACTION, "system", "Execute scripts or terminal commands"),
    "send_message": (PermissionLevel.ASK_BEFORE_ACTION, "communication", "Send messages or emails"),
    "share_file": (PermissionLevel.ASK_BEFORE_ACTION, "communication", "Upload or share files"),
    "mic_camera": (PermissionLevel.ASK_BEFORE_ACTION, "privacy", "Access microphone or camera"),
    "accessibility_enable": (PermissionLevel.ASK_BEFORE_ACTION, "android", "Trigger Android accessibility automation"),
    "folder_monitor": (PermissionLevel.ASK_BEFORE_ACTION, "windows_files", "Monitor folders continuously"),

    # Level 3 — BLOCKED (Immutable)
    "banking_payment": (PermissionLevel.BLOCKED, "security", "Banking, UPI, wallets, and financial transactions"),
    "auth_secrets": (PermissionLevel.BLOCKED, "security", "Passwords, OTPs, private keys, and recovery codes"),
    "confidential_access": (PermissionLevel.BLOCKED, "security", "Confidential and protected personal/work resources"),
    "security_bypass": (PermissionLevel.BLOCKED, "security", "Bypass OS security or disable protections"),
    "unauthorized_surveillance": (PermissionLevel.BLOCKED, "security", "Unauthorized access or surveillance"),
}


class PermissionManager:
    """Manages 3-level device action permissions with instant revocation and immutable blocks."""

    def __init__(self, db: Optional[DatabaseManager] = None):
        self.db = db
        self._policies: Dict[str, Dict[str, str]] = {}
        self._load_defaults()
        if self.db is not None:
            self._sync_db_policies()

    def _load_defaults(self) -> None:
        now = datetime.now(timezone.utc).isoformat()
        for key, (lvl, cat, desc) in DEFAULT_PERMISSION_POLICIES.items():
            self._policies[key] = {
                "action_key": key,
                "permission_level": lvl.value,
                "category": cat,
                "description": desc,
                "updated_at": now,
            }

    def _sync_db_policies(self) -> None:
        assert self.db is not None
        with self.db.transaction() as conn:
            for key, item in self._policies.items():
                conn.execute(
                    """INSERT OR IGNORE INTO permission_policies (
                        action_key, permission_level, category, description, updated_at
                    ) VALUES (?, ?, ?, ?, ?);""",
                    (key, item["permission_level"], item["category"], item["description"], item["updated_at"]),
                )
            rows = conn.execute("SELECT * FROM permission_policies;").fetchall()
            for r in rows:
                k = r["action_key"]
                # Enforce immutable Level 3 blocks even if DB was manually edited
                lvl = PermissionLevel.BLOCKED.value if k in IMMUTABLE_BLOCKED_ACTIONS else r["permission_level"]
                self._policies[k] = {
                    "action_key": k,
                    "permission_level": lvl,
                    "category": r["category"],
                    "description": r["description"] or "",
                    "updated_at": r["updated_at"],
                }

    def get_level(self, action_key: str) -> PermissionLevel:
        clean = (action_key or "").strip()
        if clean in IMMUTABLE_BLOCKED_ACTIONS:
            return PermissionLevel.BLOCKED
        entry = self._policies.get(clean)
        if not entry:
            # Unknown actions default to ASK_BEFORE_ACTION (least privilege)
            return PermissionLevel.ASK_BEFORE_ACTION
        return PermissionLevel(entry["permission_level"])

    def set_level(self, action_key: str, level: PermissionLevel) -> bool:
        clean = (action_key or "").strip()
        if not clean:
            raise ValueError("action_key cannot be empty.")
        if clean in IMMUTABLE_BLOCKED_ACTIONS and level != PermissionLevel.BLOCKED:
            logger.warning("Refused attempt to downgrade immutable BLOCKED permission '%s'.", clean)
            return False

        now = datetime.now(timezone.utc).isoformat()
        entry = self._policies.get(clean, {
            "action_key": clean,
            "category": "custom",
            "description": f"Custom policy for {clean}",
        })
        entry["permission_level"] = level.value
        entry["updated_at"] = now
        self._policies[clean] = entry

        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    """INSERT INTO permission_policies (
                        action_key, permission_level, category, description, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(action_key) DO UPDATE SET
                        permission_level = excluded.permission_level,
                        updated_at = excluded.updated_at;""",
                    (clean, level.value, entry["category"], entry["description"], now),
                )
        return True

    def revoke_permission(self, action_key: str) -> bool:
        """Immediately revokes an action permission by setting it to BLOCKED."""
        return self.set_level(action_key, PermissionLevel.BLOCKED)

    def list_policies(self) -> List[Dict[str, str]]:
        return sorted(self._policies.values(), key=lambda x: (x["category"], x["action_key"]))
