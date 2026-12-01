"""Desktop-side tools dispatching authenticated commands to a paired Android companion device."""

from __future__ import annotations
from typing import Any, Dict, Optional

from offlinemind.bridge.server import AndroidBridgeState
from offlinemind.security.protected_resources import ProtectedResourcesManager
from offlinemind.tools.base import Tool, ToolResult


class _BaseAndroidTool(Tool):
    def __init__(
        self,
        bridge_state: Optional[AndroidBridgeState] = None,
        protector: Optional[ProtectedResourcesManager] = None,
    ):
        self.bridge_state = bridge_state
        self.protector = protector

    @property
    def device_target(self) -> str:
        return "android"

    def _resolve_target_device(self, device_id: str = "") -> tuple[Optional[str], Optional[str]]:
        if not self.bridge_state:
            return None, "Android bridge is not initialized."
        devices = [d for d in self.bridge_state.auth_mgr.list_devices() if d["status"] == "APPROVED"]
        if not devices:
            return None, "No approved Android device is currently paired."
        if device_id.strip():
            match = next((d for d in devices if d["device_id"] == device_id.strip()), None)
            if not match:
                return None, f"Android device '{device_id}' is not approved or connected."
            return match["device_id"], None
        return devices[0]["device_id"], None

    def _dispatch(
        self,
        action: str,
        params: Dict[str, Any],
        device_id: str = "",
        wait_timeout: float = 0.0,
    ) -> ToolResult:
        target_id, err = self._resolve_target_device(device_id)
        if err or not target_id:
            return ToolResult(success=False, output=None, error=err)
        try:
            assert self.bridge_state is not None
            cmd_id = self.bridge_state.enqueue_command(target_id, action=action, params=params)
            if wait_timeout > 0:
                res = self.bridge_state.wait_for_result(cmd_id, timeout=wait_timeout)
                if res:
                    return ToolResult(success=res["success"], output=res.get("output"), error=res.get("error"))
            return ToolResult(
                success=True,
                output={"command_id": cmd_id, "device_id": target_id, "action": action, "status": "queued"},
            )
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))


class AndroidAppLaunchTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_app_launch"

    @property
    def description(self) -> str:
        return "Launches a permitted app on the paired Android phone."

    @property
    def permission_action(self) -> str:
        return "android_app_launch"

    def execute(self, app_or_package: str, device_id: str = "", **kwargs: Any) -> ToolResult:
        if self.protector:
            blocked, _, reason = self.protector.is_app_protected(app_or_package)
            if blocked:
                return ToolResult(success=False, output=None, error=reason or "Protected Android app blocked.")
        return self._dispatch("launch_app", {"app": app_or_package}, device_id=device_id)


class AndroidStatusTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_status"

    @property
    def description(self) -> str:
        return "Reads battery, storage, and connectivity status of the paired Android device."

    @property
    def permission_action(self) -> str:
        return "android_status"

    def execute(self, device_id: str = "", **kwargs: Any) -> ToolResult:
        target_id, err = self._resolve_target_device(device_id)
        if err or not target_id:
            return ToolResult(success=False, output=None, error=err)
        assert self.bridge_state is not None
        tel = self.bridge_state.get_telemetry(target_id)
        if tel:
            return ToolResult(success=True, output={"device_id": target_id, "telemetry": tel})
        return self._dispatch("get_status", {}, device_id=target_id)


class AndroidNotifyTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_notify"

    @property
    def description(self) -> str:
        return "Displays a notification on the paired Android device."

    @property
    def permission_action(self) -> str:
        return "android_notify"

    def execute(self, title: str, message: str, device_id: str = "", **kwargs: Any) -> ToolResult:
        if self.protector:
            s_title = self.protector.redact_sensitive_text(title)
            s_msg = self.protector.redact_sensitive_text(message)
        else:
            s_title, s_msg = title, message
        return self._dispatch("show_notification", {"title": s_title, "message": s_msg}, device_id=device_id)


class AndroidSettingsTool(_BaseAndroidTool):
    ALLOWED_SETTINGS = {"wifi", "bluetooth", "display", "sound", "battery", "storage", "apps", "location"}

    @property
    def name(self) -> str:
        return "android_open_settings"

    @property
    def description(self) -> str:
        return "Opens a supported Android Settings screen on the paired phone."

    @property
    def permission_action(self) -> str:
        return "android_settings"

    def execute(self, screen: str = "wifi", device_id: str = "", **kwargs: Any) -> ToolResult:
        clean = (screen or "").strip().lower()
        if clean not in self.ALLOWED_SETTINGS:
            return ToolResult(
                success=False,
                output=None,
                error=f"Unsupported Android settings screen '{screen}'. Allowed: {sorted(self.ALLOWED_SETTINGS)}",
            )
        return self._dispatch("open_settings", {"screen": clean}, device_id=device_id)


class AndroidFileSearchTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_file_search"

    @property
    def description(self) -> str:
        return "Searches user-permitted (SAF) folders and documents on the paired Android phone."

    @property
    def permission_action(self) -> str:
        return "android_file_search"

    def execute(self, query: str, device_id: str = "", **kwargs: Any) -> ToolResult:
        if self.protector:
            blocked, _, reason = self.protector.is_path_protected(query)
            if blocked:
                return ToolResult(success=False, output=None, error=reason or "Protected file search blocked.")
        return self._dispatch("search_files", {"query": query}, device_id=device_id)


class AndroidNoteReminderTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_note_reminder"

    @property
    def description(self) -> str:
        return "Creates a note or reminder on the paired Android device."

    @property
    def permission_action(self) -> str:
        return "note_create"

    def execute(self, title: str, body: str = "", due_at: str = "", device_id: str = "", **kwargs: Any) -> ToolResult:
        return self._dispatch("create_note", {"title": title, "body": body, "due_at": due_at}, device_id=device_id)


class AndroidSpeakTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_speak"

    @property
    def description(self) -> str:
        return "Speaks text via Text-to-Speech on the paired Android device."

    @property
    def permission_action(self) -> str:
        return "android_tts_stt"

    def execute(self, text: str, device_id: str = "", **kwargs: Any) -> ToolResult:
        return self._dispatch("speak_tts", {"text": text}, device_id=device_id)


class AndroidListenTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_listen"

    @property
    def description(self) -> str:
        return "Triggers Android Speech-to-Text microphone capture (Level 2 approval required)."

    @property
    def permission_action(self) -> str:
        return "mic_camera"

    @property
    def is_dangerous(self) -> bool:
        return True

    def execute(self, device_id: str = "", user_confirmed: bool = False, **kwargs: Any) -> ToolResult:
        if not user_confirmed:
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt="Allow OfflineMind to activate Android microphone for Speech-to-Text?",
            )
        return self._dispatch("listen_stt", {}, device_id=device_id)


class AndroidAccessibilityActionTool(_BaseAndroidTool):
    @property
    def name(self) -> str:
        return "android_accessibility_action"

    @property
    def description(self) -> str:
        return "Executes an approved UI automation action via Android AccessibilityService (Level 2 required)."

    @property
    def permission_action(self) -> str:
        return "accessibility_enable"

    @property
    def is_dangerous(self) -> bool:
        return True

    def execute(
        self,
        action_type: str,  # click_text, scroll, back, home
        target_text: str = "",
        target_package: str = "",
        device_id: str = "",
        user_confirmed: bool = False,
        **kwargs: Any,
    ) -> ToolResult:
        if self.protector and target_package:
            blocked, _, reason = self.protector.is_app_protected(target_package)
            if blocked:
                return ToolResult(success=False, output=None, error=reason or "Accessibility blocked for protected app.")
        if not user_confirmed:
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=f"Allow Android Accessibility action '{action_type}' on '{target_text or target_package}'?",
            )
        return self._dispatch(
            "accessibility_action",
            {"action_type": action_type, "target_text": target_text, "target_package": target_package},
            device_id=device_id,
        )
