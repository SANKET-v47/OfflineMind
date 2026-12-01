"""Safe read-only system inspection tools."""

from __future__ import annotations
import logging
import os
import platform
import shutil
from pathlib import Path
from typing import Any, Dict

from offlinemind.tools.base import Tool, ToolResult

logger = logging.getLogger(__name__)


class SystemInfoTool(Tool):
    """Provides hardware and operational diagnostics without invoking external shells."""

    @property
    def name(self) -> str:
        return "system_info"

    @property
    def description(self) -> str:
        return "Retrieves CPU architecture, OS platform, memory, and disk capacity."

    @property
    def permission_action(self) -> str:
        return "system_info"

    def execute(self, **kwargs: Any) -> ToolResult:
        try:
            total, used, free = shutil.disk_usage("C:\\" if os.name == "nt" else "/")
            info: Dict[str, Any] = {
                "os": platform.system(),
                "os_release": platform.release(),
                "architecture": platform.machine(),
                "processor": platform.processor(),
                "python_version": platform.python_version(),
                "disk_total_gb": round(total / (1024**3), 2),
                "disk_free_gb": round(free / (1024**3), 2),
                "disk_used_percent": round((used / total) * 100, 1),
            }
            return ToolResult(success=True, output=info)
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))


class TimeTool(Tool):
    """Returns local system time and UTC timestamp."""

    @property
    def name(self) -> str:
        return "time_tool"

    @property
    def description(self) -> str:
        return "Returns the current local date, time, and timezone."

    @property
    def permission_action(self) -> str:
        return "system_info"

    def execute(self, **kwargs: Any) -> ToolResult:
        from datetime import datetime
        now = datetime.now()
        data = {
            "local_time": now.strftime("%Y-%m-%d %H:%M:%S"),
            "iso": now.isoformat(),
            "weekday": now.strftime("%A"),
        }
        return ToolResult(success=True, output=data)


class AppLauncherTool(Tool):
    """Safely launches whitelisted desktop utility applications."""

    WHITELIST = {
        "notepad": ["notepad.exe"],
        "calculator": ["calc.exe"],
        "calc": ["calc.exe"],
        "explorer": ["explorer.exe"],
        "chrome": ["chrome.exe", "msedge.exe"],
        "edge": ["msedge.exe"],
        "browser": ["msedge.exe", "chrome.exe"],
    }

    @property
    def name(self) -> str:
        return "app_launcher"

    @property
    def description(self) -> str:
        return "Safely launches whitelisted local applications (Notepad, Calculator, Browser)."

    @property
    def permission_action(self) -> str:
        return "app_launch"

    def execute(self, app_name: str = "notepad", **kwargs: Any) -> ToolResult:
        import subprocess
        clean_app = app_name.strip().lower()
        candidates = self.WHITELIST.get(clean_app, [f"{clean_app}.exe"])

        # Check if the requested app is whitelisted
        if clean_app not in self.WHITELIST:
            return ToolResult(
                success=False,
                output=None,
                error=f"Application '{app_name}' is not in the permitted whitelist. Allowed: {list(self.WHITELIST.keys())}",
            )

        executed_app = None
        for cand in candidates:
            from offlinemind.devices.windows.apps import resolve_windows_executable
            path = resolve_windows_executable(cand)

            if path:
                try:
                    subprocess.Popen([path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    executed_app = cand
                    break
                except Exception as e:
                    logger.debug("Failed launching candidate %s: %s", cand, e)

        if executed_app:
            return ToolResult(
                success=True,
                output=f"Successfully launched application '{app_name}' (via {executed_app}).",
            )
        else:
            return ToolResult(
                success=False,
                output=None,
                error=f"Failed to launch '{app_name}': Application executable not found on system paths.",
            )
