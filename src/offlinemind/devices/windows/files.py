"""Permitted Windows file browsing, search, organization, and explicit folder monitoring."""

from __future__ import annotations
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from offlinemind.tools.base import Tool, ToolResult
from offlinemind.security.protected_resources import ProtectedResourcesManager

logger = logging.getLogger(__name__)

DEFAULT_PERMITTED_ROOTS = [
    Path.home() / "Documents",
    Path.home() / "Downloads",
    Path.home() / "Desktop",
]

FILE_ORG_CATEGORIES = {
    "Documents": {".pdf", ".docx", ".doc", ".txt", ".md", ".xlsx", ".csv", ".pptx"},
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Code": {".py", ".js", ".ts", ".json", ".yaml", ".yml", ".html", ".css", ".sql"},
}


def _resolve_permitted(
    raw_path: str,
    protector: Optional[ProtectedResourcesManager],
) -> tuple[Optional[Path], Optional[str]]:
    p = Path(raw_path).resolve()
    if protector is not None:
        blocked, _, reason = protector.is_path_protected(p, enforce_permitted_roots=True)
        if blocked:
            return None, reason or "Access denied by ProtectedResourcesManager."
    return p, None


class WinFileBrowseTool(Tool):
    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector

    @property
    def name(self) -> str:
        return "win_file_browse"

    @property
    def description(self) -> str:
        return "Lists files and folders inside a permitted directory (excluding protected items)."

    @property
    def permission_action(self) -> str:
        return "file_browse"

    def execute(self, directory: str = "", limit: int = 50, **kwargs: Any) -> ToolResult:
        target_str = directory.strip() or str(Path.home() / "Documents")
        target, err = _resolve_permitted(target_str, self.protector)
        if err or target is None:
            return ToolResult(success=False, output=None, error=err)
        if not target.exists() or not target.is_dir():
            return ToolResult(success=False, output=None, error=f"Directory not found: {target_str}")

        items: List[Dict[str, Any]] = []
        for entry in sorted(target.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
            if self.protector:
                blocked, _, _ = self.protector.is_path_protected(entry, enforce_permitted_roots=True)
                if blocked:
                    continue
            items.append({
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
                "size_bytes": entry.stat().st_size if entry.is_file() else 0,
            })
            if len(items) >= limit:
                break
        return ToolResult(success=True, output={"directory": str(target), "items": items})


class WinFileSearchTool(Tool):
    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector

    @property
    def name(self) -> str:
        return "win_file_search"

    @property
    def description(self) -> str:
        return "Searches filenames inside a permitted folder (automatically skips protected paths)."

    @property
    def permission_action(self) -> str:
        return "file_search"

    def execute(self, query: str, directory: str = "", limit: int = 25, **kwargs: Any) -> ToolResult:
        q = (query or "").strip().lower()
        if not q:
            return ToolResult(success=False, output=None, error="Search query cannot be empty.")

        roots = [Path(directory).resolve()] if directory.strip() else (
            self.protector.permitted_roots if (self.protector and self.protector.permitted_roots) else DEFAULT_PERMITTED_ROOTS
        )

        matches: List[str] = []
        for root in roots:
            if not root.exists() or not root.is_dir():
                continue
            if self.protector:
                blocked, _, _ = self.protector.is_path_protected(root, enforce_permitted_roots=True)
                if blocked:
                    continue
            for p in root.rglob("*"):
                if q in p.name.lower():
                    if self.protector:
                        blocked, _, _ = self.protector.is_path_protected(p, enforce_permitted_roots=True)
                        if blocked:
                            continue
                    matches.append(str(p))
                    if len(matches) >= limit:
                        return ToolResult(success=True, output=matches)
        return ToolResult(success=True, output=matches)


class WinFileOrganizeTool(Tool):
    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector

    @property
    def name(self) -> str:
        return "win_file_organize"

    @property
    def description(self) -> str:
        return "Creates folders, renames, moves, copies, or organizes files inside permitted directories."

    @property
    def permission_action(self) -> str:
        return "file_organize"

    def execute(
        self,
        action: str,  # mkdir, move, copy, rename, organize_folder
        source_path: str,
        dest_path: str = "",
        **kwargs: Any,
    ) -> ToolResult:
        act = (action or "").strip().lower()
        src, err = _resolve_permitted(source_path, self.protector)
        if err or src is None:
            return ToolResult(success=False, output=None, error=err)

        if act == "mkdir":
            src.mkdir(parents=True, exist_ok=True)
            return ToolResult(success=True, output=f"Created directory '{src}'.")

        if not src.exists():
            return ToolResult(success=False, output=None, error=f"Source path not found: {src}")

        if act == "organize_folder":
            if not src.is_dir():
                return ToolResult(success=False, output=None, error=f"Not a directory: {src}")
            moved: List[str] = []
            for item in list(src.iterdir()):
                if not item.is_file():
                    continue
                if self.protector:
                    blocked, _, _ = self.protector.is_path_protected(item, enforce_permitted_roots=True)
                    if blocked:
                        continue
                ext = item.suffix.lower()
                bucket = "Other"
                for cat, exts in FILE_ORG_CATEGORIES.items():
                    if ext in exts:
                        bucket = cat
                        break
                target_dir = src / bucket
                target_dir.mkdir(exist_ok=True)
                target_file = target_dir / item.name
                if not target_file.exists():
                    shutil.move(str(item), str(target_file))
                    moved.append(f"{item.name} -> {bucket}/")
            return ToolResult(success=True, output={"organized_count": len(moved), "moved": moved})

        if not dest_path.strip():
            return ToolResult(success=False, output=None, error="dest_path is required for move/copy/rename.")
        dst, dst_err = _resolve_permitted(dest_path, self.protector)
        if dst_err or dst is None:
            return ToolResult(success=False, output=None, error=dst_err)

        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            return ToolResult(success=False, output=None, error=f"Destination already exists (refusing silent overwrite): {dst}")

        if act in {"move", "rename"}:
            shutil.move(str(src), str(dst))
            return ToolResult(success=True, output=f"Moved '{src.name}' to '{dst}'.")
        elif act == "copy":
            if src.is_dir():
                shutil.copytree(str(src), str(dst))
            else:
                shutil.copy2(str(src), str(dst))
            return ToolResult(success=True, output=f"Copied '{src.name}' to '{dst}'.")

        return ToolResult(success=False, output=None, error=f"Unsupported file organize action: {action}")


class WinFolderMonitorTool(Tool):
    """Explicitly enabled folder monitoring snapshot tracker (Level 2 approval required)."""

    def __init__(self, protector: Optional[ProtectedResourcesManager] = None):
        self.protector = protector
        self._watched: Dict[str, Dict[str, Any]] = {}

    @property
    def name(self) -> str:
        return "win_folder_monitor"

    @property
    def description(self) -> str:
        return "Enables, disables, or inspects explicit monitoring of a non-protected folder."

    @property
    def permission_action(self) -> str:
        return "folder_monitor"

    @property
    def is_dangerous(self) -> bool:
        return True

    def execute(self, action: str = "status", directory: str = "", user_confirmed: bool = False, **kwargs: Any) -> ToolResult:
        act = (action or "status").strip().lower()
        if act == "status":
            return ToolResult(success=True, output=list(self._watched.values()))

        if not user_confirmed:
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=f"Allow folder monitoring action '{act}' on '{directory}'?",
            )

        target, err = _resolve_permitted(directory, self.protector)
        if err or target is None:
            return ToolResult(success=False, output=None, error=err)
        if not target.exists() or not target.is_dir():
            return ToolResult(success=False, output=None, error=f"Directory not found: {directory}")

        key = str(target)
        if act == "enable":
            files = {p.name: p.stat().st_mtime for p in target.iterdir() if p.is_file()}
            self._watched[key] = {
                "directory": key,
                "enabled_at": datetime.now(timezone.utc).isoformat(),
                "file_count": len(files),
                "snapshot": files,
            }
            return ToolResult(success=True, output=f"Folder monitoring enabled for '{key}' ({len(files)} files).")
        elif act == "disable":
            self._watched.pop(key, None)
            return ToolResult(success=True, output=f"Folder monitoring disabled for '{key}'.")
        elif act == "diff":
            prev = self._watched.get(key)
            if not prev:
                return ToolResult(success=False, output=None, error=f"Monitoring not enabled for '{key}'.")
            current = {p.name: p.stat().st_mtime for p in target.iterdir() if p.is_file()}
            added = [n for n in current if n not in prev["snapshot"]]
            removed = [n for n in prev["snapshot"] if n not in current]
            modified = [n for n in current if n in prev["snapshot"] and current[n] != prev["snapshot"][n]]
            prev["snapshot"] = current
            return ToolResult(success=True, output={"added": added, "removed": removed, "modified": modified})

        return ToolResult(success=False, output=None, error=f"Unknown monitor action: {action}")
