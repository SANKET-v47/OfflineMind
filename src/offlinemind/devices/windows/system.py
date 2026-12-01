"""Windows system telemetry and non-sensitive process inspection using psutil."""

from __future__ import annotations
import os
import platform
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import psutil

from offlinemind.tools.base import Tool, ToolResult
from offlinemind.security.protected_resources import ProtectedResourcesManager


class WinSystemMonitorTool(Tool):
    @property
    def name(self) -> str:
        return "win_system_monitor"

    @property
    def description(self) -> str:
        return "Reads CPU, RAM, storage, battery, network interfaces, and system date/time."

    @property
    def permission_action(self) -> str:
        return "system_info"

    def execute(self, **kwargs: Any) -> ToolResult:
        try:
            mem = psutil.virtual_memory()
            total_disk, used_disk, free_disk = shutil.disk_usage("C:\\" if os.name == "nt" else "/")
            battery = psutil.sensors_battery()
            net_stats = psutil.net_if_stats()
            active_ifaces = [name for name, st in net_stats.items() if st.isup]
            now = datetime.now()

            info: Dict[str, Any] = {
                "os": f"{platform.system()} {platform.release()}",
                "architecture": platform.machine(),
                "local_time": now.strftime("%Y-%m-%d %H:%M:%S"),
                "utc_time": datetime.now(timezone.utc).isoformat(),
                "cpu_percent": psutil.cpu_percent(interval=0.1),
                "cpu_cores": psutil.cpu_count(logical=True),
                "ram_total_gb": round(mem.total / (1024**3), 2),
                "ram_available_gb": round(mem.available / (1024**3), 2),
                "ram_used_percent": mem.percent,
                "disk_total_gb": round(total_disk / (1024**3), 2),
                "disk_free_gb": round(free_disk / (1024**3), 2),
                "disk_used_percent": round((used_disk / total_disk) * 100, 1),
                "battery_percent": round(battery.percent, 1) if battery else None,
                "battery_plugged": bool(battery.power_plugged) if battery else None,
                "active_network_interfaces": active_ifaces[:10],
            }
            return ToolResult(success=True, output=info)
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))


class WinProcessListTool(Tool):
    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector

    @property
    def name(self) -> str:
        return "win_process_list"

    @property
    def description(self) -> str:
        return "Lists running non-sensitive processes (names, PIDs, memory) without exposing command secrets."

    @property
    def permission_action(self) -> str:
        return "process_list"

    def execute(self, filter_name: str = "", limit: int = 25, **kwargs: Any) -> ToolResult:
        q = (filter_name or "").strip().lower()
        procs: List[Dict[str, Any]] = []
        for proc in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                pname = proc.info.get("name") or ""
                if q and q not in pname.lower():
                    continue
                if self.protector:
                    blocked, _, _ = self.protector.is_app_protected(pname)
                    if blocked:
                        continue
                mem_mb = round((proc.info["memory_info"].rss / (1024**2)), 1) if proc.info.get("memory_info") else 0.0
                procs.append({"pid": proc.info["pid"], "name": pname, "memory_mb": mem_mb})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        procs.sort(key=lambda x: x["memory_mb"], reverse=True)
        return ToolResult(success=True, output=procs[:limit])
