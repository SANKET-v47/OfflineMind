"""Windows Desktop automation and telemetry tools."""

from offlinemind.devices.windows.apps import (
    WinAppSearchTool,
    WinAppLaunchTool,
    WinAppSwitchTool,
    WinAppCloseTool,
    WinShortcutTool,
)
from offlinemind.devices.windows.files import (
    WinFileBrowseTool,
    WinFileSearchTool,
    WinFileOrganizeTool,
    WinFolderMonitorTool,
)
from offlinemind.devices.windows.system import (
    WinSystemMonitorTool,
    WinProcessListTool,
)
from offlinemind.devices.windows.automation import (
    WinOpenWebsiteTool,
    WinSettingsTool,
    WinReminderTool,
    WinClipboardTool,
    WinTerminalCommandTool,
)

__all__ = [
    "WinAppSearchTool",
    "WinAppLaunchTool",
    "WinAppSwitchTool",
    "WinAppCloseTool",
    "WinShortcutTool",
    "WinFileBrowseTool",
    "WinFileSearchTool",
    "WinFileOrganizeTool",
    "WinFolderMonitorTool",
    "WinSystemMonitorTool",
    "WinProcessListTool",
    "WinOpenWebsiteTool",
    "WinSettingsTool",
    "WinReminderTool",
    "WinClipboardTool",
    "WinTerminalCommandTool",
]
