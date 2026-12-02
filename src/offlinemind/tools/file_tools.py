"""File management tools with path traversal protection and safety confirmations."""

from __future__ import annotations
import logging
import os
from pathlib import Path
from typing import Any, Optional, Tuple

from offlinemind.tools.base import Tool, ToolResult

logger = logging.getLogger(__name__)

SENSITIVE_PATH_FRAGMENTS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "passwords",
    "secrets",
)
SENSITIVE_FILENAMES = {".env", ".env.local", ".env.production", "shadow", "passwd"}
SENSITIVE_EXTENSIONS = {".pem", ".key", ".pfx", ".p12", ".kdbx"}
SYSTEM_DIR_PREFIXES = ("c:\\windows", "c:\\program files", "c:\\program files (x86)", "/etc", "/bin", "/sbin", "/usr")


def _contains_symlink(raw_path: Path) -> bool:
    """Detects whether the path itself or any ancestor component is a symbolic link."""
    expanded = Path(os.path.abspath(os.fspath(raw_path)))
    for candidate in (expanded, *expanded.parents):
        try:
            if candidate.is_symlink():
                return True
        except OSError:
            return True
    return False


def check_sensitive_path(target: Path) -> Optional[str]:
    """Returns a security block reason if target touches sensitive or protected system paths."""
    resolved = Path(os.path.realpath(os.fspath(target)))
    resolved_str = str(resolved)
    lower_path = resolved_str.lower()

    for check_p in (Path(os.path.abspath(os.fspath(target))), resolved):
        name = check_p.name.lower()
        if name in SENSITIVE_FILENAMES or check_p.suffix.lower() in SENSITIVE_EXTENSIONS:
            return f"Access blocked by security policy: '{check_p.name}' is a protected credential/config file."

        parts = {p.lower() for p in check_p.parts}
        for frag in SENSITIVE_PATH_FRAGMENTS:
            if frag in parts or frag in name:
                return f"Access blocked by security policy: path matches protected resource '{frag}'."

    for prefix in SYSTEM_DIR_PREFIXES:
        if lower_path.startswith(prefix):
            return f"Access blocked by security policy: protected OS directory '{resolved_str}'."

    return None


def validate_safe_file_path(raw_path: str | Path) -> Tuple[Optional[Path], Optional[str]]:
    """Validates a file path against symlink escapes and protected-path policies."""
    candidate = Path(raw_path)
    if _contains_symlink(candidate):
        return None, f"Access blocked by security policy: symlink-based path '{raw_path}' is not permitted."

    resolved = Path(os.path.realpath(os.fspath(candidate)))
    block_reason = check_sensitive_path(candidate)
    if block_reason:
        return None, block_reason
    return resolved, None


class ReadFileTool(Tool):
    """Safely reads contents of a text file."""

    @property
    def name(self) -> str:
        return "read_file"

    @property
    def description(self) -> str:
        return "Reads the contents of a local text or markdown file."

    def execute(self, path: str, max_chars: int = 10000, **kwargs: Any) -> ToolResult:
        try:
            target, block_reason = validate_safe_file_path(path)
            if block_reason or target is None:
                return ToolResult(success=False, output=None, error=block_reason or "Blocked path")
            if not target.exists():
                return ToolResult(success=False, output=None, error=f"File not found: {path}")
            if not target.is_file():
                return ToolResult(success=False, output=None, error=f"Path is not a file: {path}")

            with open(target, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(max_chars)
            return ToolResult(success=True, output=content)
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))


class WriteFileTool(Tool):
    """Safely writes content to a file. Requires confirmation if overwriting."""

    @property
    def name(self) -> str:
        return "write_file"

    @property
    def description(self) -> str:
        return "Writes text content to a file. Overwrites require user approval."

    def execute(self, path: str, content: str, user_confirmed: bool = False, **kwargs: Any) -> ToolResult:
        try:
            target, block_reason = validate_safe_file_path(path)
            if block_reason or target is None:
                return ToolResult(success=False, output=None, error=block_reason or "Blocked path")
            if target.exists() and not user_confirmed:
                return ToolResult(
                    success=False,
                    output=None,
                    requires_confirmation=True,
                    confirmation_prompt=f"Overwrite existing file '{target}'? Confirm overwrite?",
                )

            target.parent.mkdir(parents=True, exist_ok=True)
            # Revalidate right before opening for write
            rechecked, re_block = validate_safe_file_path(target)
            if re_block or rechecked is None:
                return ToolResult(success=False, output=None, error=re_block or "Blocked path")

            with open(rechecked, "w", encoding="utf-8") as f:
                f.write(content)
            return ToolResult(success=True, output=f"Successfully wrote {len(content)} characters to {rechecked.name}")
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))


class DeleteFileTool(Tool):
    """Deletes a local file. Always dangerous; strictly requires user confirmation."""

    @property
    def name(self) -> str:
        return "delete_file"

    @property
    def description(self) -> str:
        return "Permanently deletes a file. Always requires user confirmation."

    @property
    def is_dangerous(self) -> bool:
        return True

    def execute(self, path: str, user_confirmed: bool = False, **kwargs: Any) -> ToolResult:
        target, block_reason = validate_safe_file_path(path)
        if block_reason or target is None:
            return ToolResult(success=False, output=None, error=block_reason or "Blocked path")
        if not target.exists():
            return ToolResult(success=False, output=None, error=f"File not found: {path}")

        if not user_confirmed:
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=f"Are you sure you want to PERMANENTLY delete '{target}'?",
            )

        try:
            # Revalidate resolved path & symlink safety immediately prior to unlink
            rechecked, re_block = validate_safe_file_path(path)
            if re_block or rechecked is None:
                return ToolResult(success=False, output=None, error=re_block or "Blocked path")
            rechecked.unlink()
            return ToolResult(success=True, output=f"Successfully deleted {rechecked.name}")
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))
