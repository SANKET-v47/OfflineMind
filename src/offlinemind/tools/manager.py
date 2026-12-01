"""Secure Tool Execution Gateway enforcing Protected Resources, 3-Tier Permissions, Approvals, Audit Logs, and Emergency Stop."""

from __future__ import annotations
import logging
from typing import Dict, List, Optional, Any

from offlinemind.bridge.server import AndroidBridgeState
from offlinemind.control.approvals import UserApprovalManager
from offlinemind.control.audit_logger import ActivityAuditLogger
from offlinemind.control.emergency import EmergencyStopController
from offlinemind.db.connection import DatabaseManager
from offlinemind.devices.android.android_tools import (
    AndroidAccessibilityActionTool,
    AndroidAppLaunchTool,
    AndroidFileSearchTool,
    AndroidListenTool,
    AndroidNoteReminderTool,
    AndroidNotifyTool,
    AndroidSettingsTool,
    AndroidSpeakTool,
    AndroidStatusTool,
)
from offlinemind.devices.windows.apps import (
    WinAppCloseTool,
    WinAppLaunchTool,
    WinAppSearchTool,
    WinAppSwitchTool,
    WinShortcutTool,
)
from offlinemind.devices.windows.automation import (
    WinClipboardTool,
    WinOpenWebsiteTool,
    WinReminderTool,
    WinSettingsTool,
    WinTerminalCommandTool,
)
from offlinemind.devices.windows.files import (
    WinFileBrowseTool,
    WinFileOrganizeTool,
    WinFileSearchTool,
    WinFolderMonitorTool,
    DEFAULT_PERMITTED_ROOTS,
)
from offlinemind.devices.windows.system import WinProcessListTool, WinSystemMonitorTool
from offlinemind.security.permissions import PermissionLevel, PermissionManager
from offlinemind.security.protected_resources import ProtectedResourcesManager
from offlinemind.tools.base import Tool, ToolResult
from offlinemind.tools.calculator import CalculatorTool
from offlinemind.tools.file_tools import DeleteFileTool, ReadFileTool, WriteFileTool
from offlinemind.tools.system_tools import AppLauncherTool, SystemInfoTool, TimeTool

logger = logging.getLogger(__name__)


class ToolManager:
    """Central secure execution layer for all Windows, Android, and local tools."""

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        protector: Optional[ProtectedResourcesManager] = None,
        permission_mgr: Optional[PermissionManager] = None,
        approval_mgr: Optional[UserApprovalManager] = None,
        audit_logger: Optional[ActivityAuditLogger] = None,
        emergency_ctrl: Optional[EmergencyStopController] = None,
        bridge_state: Optional[AndroidBridgeState] = None,
    ):
        self.db = db
        self.protector = protector or ProtectedResourcesManager(
            db=db,
            permitted_roots=DEFAULT_PERMITTED_ROOTS,
        )
        self.permission_mgr = permission_mgr or PermissionManager(db=db)
        self.approval_mgr = approval_mgr or UserApprovalManager(db=db, protector=self.protector)
        self.audit_logger = audit_logger or ActivityAuditLogger(db=db, protector=self.protector)
        self.emergency_ctrl = emergency_ctrl or EmergencyStopController()
        self.bridge_state = bridge_state

        # Cancel pending approvals automatically on Emergency Stop
        self.emergency_ctrl.register_on_stop(self.approval_mgr.cancel_all_pending)

        self._tools: Dict[str, Tool] = {}
        self._register_default_tools()

    def _register_default_tools(self) -> None:
        # Core & Calculator
        self.register(CalculatorTool())
        self.register(SystemInfoTool())
        self.register(TimeTool())
        self.register(AppLauncherTool())
        self.register(ReadFileTool(protector=self.protector))
        self.register(WriteFileTool(protector=self.protector))
        self.register(DeleteFileTool(protector=self.protector))

        # Windows Device Tools
        self.register(WinAppSearchTool())
        self.register(WinAppLaunchTool())
        self.register(WinAppSwitchTool())
        self.register(WinAppCloseTool())
        self.register(WinShortcutTool())
        self.register(WinFileBrowseTool(protector=self.protector))
        self.register(WinFileSearchTool(protector=self.protector))
        self.register(WinFileOrganizeTool(protector=self.protector))
        self.register(WinFolderMonitorTool(protector=self.protector))
        self.register(WinSystemMonitorTool())
        self.register(WinProcessListTool(protector=self.protector))
        self.register(WinOpenWebsiteTool(protector=self.protector))
        self.register(WinSettingsTool())
        self.register(WinReminderTool(db=self.db))
        self.register(WinClipboardTool(protector=self.protector))
        self.register(WinTerminalCommandTool())

        # Android Companion Tools
        self.register(AndroidAppLaunchTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidStatusTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidNotifyTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidSettingsTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidFileSearchTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidNoteReminderTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidSpeakTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidListenTool(bridge_state=self.bridge_state, protector=self.protector))
        self.register(AndroidAccessibilityActionTool(bridge_state=self.bridge_state, protector=self.protector))

    def attach_bridge_state(self, bridge_state: AndroidBridgeState) -> None:
        self.bridge_state = bridge_state
        for tool in self._tools.values():
            if hasattr(tool, "bridge_state"):
                tool.bridge_state = bridge_state

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def list_tools(self) -> List[Dict[str, Any]]:
        """Returns catalog of available tools with their permission level."""
        return [
            {
                "name": t.name,
                "description": t.description,
                "is_dangerous": t.is_dangerous,
                "permission_action": t.permission_action,
                "permission_level": self.permission_mgr.get_level(t.permission_action).value,
                "device_target": t.device_target,
            }
            for t in self._tools.values()
        ]

    def _inspect_protected_arguments(self, tool: Tool, arguments: Dict[str, Any]) -> Optional[tuple[str, str]]:
        """Pre-execution non-bypassable ProtectedResourcesManager gate across all argument types."""
        # 1. File path arguments
        for key in ("path", "source_path", "dest_path", "directory"):
            val = arguments.get(key)
            if isinstance(val, str) and val.strip():
                enforce_roots = tool.name.startswith("win_file_") or tool.name == "win_folder_monitor"
                blocked, cat, reason = self.protector.is_path_protected(val, enforce_permitted_roots=enforce_roots)
                if blocked:
                    return cat or "confidential_information", reason or "Protected path blocked."

        # 2. App / Process / Package / Window title arguments
        for key in ("app_name", "app_or_package", "process_name", "title_query", "target_package"):
            val = arguments.get(key)
            if isinstance(val, str) and val.strip():
                blocked, cat, reason = self.protector.is_app_protected(val)
                if blocked:
                    return cat or "banking_and_payments", reason or "Protected application blocked."

        # 3. URL arguments
        for key in ("url", "target_url"):
            val = arguments.get(key)
            if isinstance(val, str) and val.strip():
                blocked, cat, reason = self.protector.is_url_protected(val)
                if blocked:
                    return cat or "banking_and_payments", reason or "Protected URL blocked."

        # 4. Command arguments
        if isinstance(arguments.get("command"), str) and arguments["command"].strip():
            blocked, cat, reason = self.protector.is_command_protected(arguments["command"])
            if blocked:
                return cat or "authentication_and_secrets", reason or "Protected command blocked."

        return None

    def execute(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        user_confirmed: bool = False,
        approval_request_id: Optional[str] = None,
    ) -> ToolResult:
        """Validates emergency stop, protected resources, permissions, and approvals before execution."""
        tool = self.get_tool(tool_name)
        if not tool:
            return ToolResult(success=False, output=None, error=f"Unknown tool: '{tool_name}'")

        # 1. Emergency Stop & Pause check
        can_run, halt_reason = self.emergency_ctrl.can_execute()
        if not can_run:
            self.audit_logger.log_event(
                tool.device_target, tool.name, tool.permission_action, "BLOCKED", "EMERGENCY_STOPPED",
                summary=halt_reason or "Blocked by emergency/pause control.",
            )
            return ToolResult(success=False, output=None, error=halt_reason, blocked=True)

        # 2. Protected Resources Gate (cannot be overridden by user_confirmed=True!)
        prot_hit = self._inspect_protected_arguments(tool, arguments)
        if prot_hit:
            cat, reason = prot_hit
            self.audit_logger.log_event(
                tool.device_target, tool.name, tool.permission_action, PermissionLevel.BLOCKED.value,
                "BLOCKED", rule_matched=cat, summary=reason,
            )
            return ToolResult(
                success=False,
                output=None,
                error=f"[Protected Resource Blocked] {reason}",
                blocked=True,
            )

        # 3. Permission Level check
        perm_level = self.permission_mgr.get_level(tool.permission_action)
        if perm_level == PermissionLevel.BLOCKED:
            msg = f"Action '{tool.permission_action}' is BLOCKED by security policy."
            self.audit_logger.log_event(
                tool.device_target, tool.name, tool.permission_action, PermissionLevel.BLOCKED.value,
                "BLOCKED", rule_matched=tool.permission_action, summary=msg,
            )
            return ToolResult(success=False, output=None, error=msg, blocked=True)

        # Check if approved via UserApprovalManager request ID
        is_approved = user_confirmed
        if approval_request_id:
            req = self.approval_mgr.get_request(approval_request_id)
            if req and req.get("status") == "APPROVED" and req.get("tool_name") == tool.name:
                is_approved = True

        # Level 2 ASK_BEFORE_ACTION (or tool.is_dangerous)
        if (perm_level == PermissionLevel.ASK_BEFORE_ACTION or tool.is_dangerous) and not is_approved:
            prompt_msg = f"Approval required to run '{tool.name}' ({tool.permission_action})."
            req = self.approval_mgr.create_request(
                tool_name=tool.name,
                action_summary=prompt_msg,
                arguments=arguments,
                permission_level=perm_level.value,
                device_id=tool.device_target,
            )
            self.audit_logger.log_event(
                tool.device_target, tool.name, tool.permission_action, perm_level.value,
                "ASK_PENDING", summary=f"Approval request {req['request_id']} queued.",
            )
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=prompt_msg,
                approval_request_id=req["request_id"],
            )

        # 4. Execute tool
        try:
            result = tool.execute(user_confirmed=is_approved, **arguments)
            if isinstance(result.output, str):
                result.output = self.protector.redact_sensitive_text(result.output)

            if result.blocked:
                outcome = "BLOCKED"
            elif result.requires_confirmation:
                outcome = "ASK_PENDING"
            elif result.success:
                outcome = "APPROVED" if is_approved and (perm_level == PermissionLevel.ASK_BEFORE_ACTION or tool.is_dangerous) else "ALLOWED"
            else:
                outcome = "ERROR"

            self.audit_logger.log_event(
                tool.device_target,
                tool.name,
                tool.permission_action,
                perm_level.value,
                outcome,
                summary=str(result.error or result.output or "")[:200],
            )
            return result
        except Exception as e:
            logger.error("Error executing tool '%s': %s", tool_name, e)
            self.audit_logger.log_event(
                tool.device_target, tool.name, tool.permission_action, perm_level.value,
                "ERROR", summary=str(e),
            )
            return ToolResult(success=False, output=None, error=str(e))

    def execute_approved_request(self, request_id: str) -> ToolResult:
        """Executes a previously PENDING request after explicit user approval."""
        req = self.approval_mgr.approve(request_id)
        if not req:
            return ToolResult(success=False, output=None, error="Approval request not found or already resolved.")
        return self.execute(
            tool_name=req["tool_name"],
            arguments=req.get("raw_arguments", {}),
            user_confirmed=True,
            approval_request_id=request_id,
        )

