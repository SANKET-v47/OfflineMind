"""Tool manager and sandboxed execution orchestrator."""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Dict, List, Optional, Any

from offlinemind.config import DATA_DIR
from offlinemind.tools.base import Tool, ToolResult
from offlinemind.tools.calculator import CalculatorTool
from offlinemind.tools.file_tools import ReadFileTool, WriteFileTool, DeleteFileTool, validate_safe_file_path
from offlinemind.tools.system_tools import SystemInfoTool, TimeTool, AppLauncherTool

logger = logging.getLogger(__name__)

_SECRET_REDACT_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api_key|apikey|authorization|private_key)\b(\s*[:=]\s*)\S+"
)


@dataclass
class _PendingApproval:
    token: str
    tool_name: str
    action_digest: str
    operation: str
    target_path: Optional[str]
    expected_resolved_path: Optional[str]
    operation_summary: Dict[str, Any]
    expires_at_mono: float
    expires_at_iso: str


class ToolManager:
    """Registers tools, validates arguments, enforces approval tokens & audit logs, and executes actions."""

    def __init__(
        self,
        audit_log_path: Optional[Path | str] = None,
        approval_ttl_sec: float = 120.0,
        strict_tokens: bool = True,
    ):
        self._tools: Dict[str, Tool] = {}
        self._lock = threading.RLock()
        self._pending_approvals: Dict[str, _PendingApproval] = {}
        self.approval_ttl_sec = approval_ttl_sec
        self.strict_tokens = strict_tokens
        self.audit_log_path = Path(audit_log_path) if audit_log_path else (DATA_DIR / "tool_audit.jsonl")
        self._register_default_tools()

    def _register_default_tools(self) -> None:
        self.register(CalculatorTool())
        self.register(SystemInfoTool())
        self.register(TimeTool())
        self.register(AppLauncherTool())
        self.register(ReadFileTool())
        self.register(WriteFileTool())
        self.register(DeleteFileTool())

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def list_tools(self) -> List[Dict[str, Any]]:
        """Returns catalog of available tools."""
        return [
            {
                "name": t.name,
                "description": t.description,
                "is_dangerous": t.is_dangerous,
            }
            for t in self._tools.values()
        ]

    @staticmethod
    def _sanitize_reason(reason: str) -> str:
        if not reason:
            return ""
        scrubbed = _SECRET_REDACT_RE.sub(r"\1\2[REDACTED]", str(reason))
        return scrubbed[:240]

    @staticmethod
    def _canonical_arguments(arguments: Dict[str, Any]) -> Dict[str, Any]:
        normalized: Dict[str, Any] = {}
        for k, v in arguments.items():
            if k == "path" and v is not None:
                normalized[k] = os.path.realpath(os.fspath(Path(str(v))))
            else:
                normalized[k] = v
        return normalized

    @classmethod
    def _compute_action_digest(cls, tool_name: str, arguments: Dict[str, Any]) -> str:
        payload = json.dumps(
            {"tool_name": tool_name, "arguments": cls._canonical_arguments(arguments)},
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _classify_operation(tool_name: str, arguments: Dict[str, Any]) -> str:
        if tool_name == "delete_file":
            return "delete"
        if tool_name == "write_file":
            raw_path = arguments.get("path")
            if raw_path and Path(os.path.realpath(os.fspath(Path(str(raw_path))))).exists():
                return "overwrite"
            return "write"
        if tool_name == "read_file":
            return "read"
        return "execute"

    def _prune_expired_locked(self) -> None:
        now = time.monotonic()
        expired = [tok for tok, rec in self._pending_approvals.items() if now > rec.expires_at_mono]
        for tok in expired:
            rec = self._pending_approvals.pop(tok, None)
            if rec:
                self._write_audit_event(
                    event_type="APPROVAL_EXPIRED",
                    tool_name=rec.tool_name,
                    operation=rec.operation,
                    target_path=rec.target_path,
                    action_digest=rec.action_digest,
                    outcome="expired",
                    reason="Pending approval token expired before execution.",
                    require_durable=False,
                )

    def _write_audit_event(
        self,
        event_type: str,
        tool_name: str,
        operation: str,
        target_path: Optional[str],
        action_digest: str,
        outcome: str,
        reason: str = "",
        require_durable: bool = False,
    ) -> bool:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "tool_name": tool_name,
            "operation": operation,
            "target_path": target_path,
            "action_digest": action_digest[:16],
            "outcome": outcome,
            "reason": self._sanitize_reason(reason),
        }
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                with open(self.audit_log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                    if require_durable:
                        f.flush()
                        os.fsync(f.fileno())
            return True
        except Exception as e:
            logger.warning("Failed writing tool audit event (%s): %s", event_type, e)
            return False

    def _issue_approval(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        operation: str,
        confirmation_prompt: str,
        resolved_path: Optional[Path],
    ) -> ToolResult:
        with self._lock:
            self._prune_expired_locked()
            action_digest = self._compute_action_digest(tool_name, arguments)
            target_str = str(resolved_path) if resolved_path is not None else (str(arguments.get("path")) if "path" in arguments else None)
            summary = {
                "tool_name": tool_name,
                "operation": operation,
                "target_path": target_str,
            }
            token = secrets.token_urlsafe(32)
            now_mono = time.monotonic()
            expires_mono = now_mono + self.approval_ttl_sec
            expires_iso = (datetime.now(timezone.utc) + timedelta(seconds=self.approval_ttl_sec)).isoformat()

            record = _PendingApproval(
                token=token,
                tool_name=tool_name,
                action_digest=action_digest,
                operation=operation,
                target_path=target_str,
                expected_resolved_path=target_str if resolved_path is not None else None,
                operation_summary=summary,
                expires_at_mono=expires_mono,
                expires_at_iso=expires_iso,
            )

            if not self._write_audit_event(
                event_type="APPROVAL_REQUESTED",
                tool_name=tool_name,
                operation=operation,
                target_path=target_str,
                action_digest=action_digest,
                outcome="pending",
                reason=confirmation_prompt,
                require_durable=True,
            ):
                return ToolResult(
                    success=False,
                    output=None,
                    error="Security audit log write failed; destructive operation blocked (fail-closed).",
                )

            self._pending_approvals[token] = record
            return ToolResult(
                success=False,
                output=None,
                requires_confirmation=True,
                confirmation_prompt=confirmation_prompt,
                approval_token=token,
                approval_expires_at=expires_iso,
                operation_summary=summary,
            )

    def reject_approval(self, approval_token: Optional[str], reason: str = "User rejected") -> bool:
        """Cancels a pending approval token and records rejection in the audit log."""
        if not approval_token:
            return False
        with self._lock:
            record = self._pending_approvals.pop(approval_token, None)
            if record is None:
                return False
            self._write_audit_event(
                event_type="APPROVAL_REJECTED",
                tool_name=record.tool_name,
                operation=record.operation,
                target_path=record.target_path,
                action_digest=record.action_digest,
                outcome="rejected",
                reason=reason,
                require_durable=True,
            )
            return True

    def execute(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        user_confirmed: bool = False,
        approval_token: Optional[str] = None,
    ) -> ToolResult:
        """Validates paths, tokens, and permissions before executing a tool."""
        action_digest = self._compute_action_digest(tool_name, arguments)
        operation = self._classify_operation(tool_name, arguments)

        tool = self.get_tool(tool_name)
        if not tool:
            self._write_audit_event(
                event_type="TOOL_UNKNOWN",
                tool_name=tool_name,
                operation=operation,
                target_path=None,
                action_digest=action_digest,
                outcome="failed",
                reason=f"Unknown tool: '{tool_name}'",
                require_durable=False,
            )
            return ToolResult(success=False, output=None, error=f"Unknown tool: '{tool_name}'")

        # Validate required arguments before path checks, approval tokens, or tool execution
        if tool_name in ("read_file", "write_file", "delete_file"):
            raw_path = arguments.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                return ToolResult(success=False, output=None, error=f"Missing required 'path' argument for '{tool_name}'.")
            if tool_name == "write_file" and (not isinstance(arguments.get("content"), str)):
                return ToolResult(success=False, output=None, error="Missing required string 'content' argument for 'write_file'.")
        elif tool_name == "calculator":
            expr = arguments.get("expression")
            if not isinstance(expr, str) or not expr.strip():
                return ToolResult(success=False, output=None, error="Missing required 'expression' argument for 'calculator'.")
        elif tool_name == "app_launcher":
            app_name = arguments.get("app_name")
            if not isinstance(app_name, str) or not app_name.strip():
                return ToolResult(success=False, output=None, error="Missing required 'app_name' argument for 'app_launcher'.")

        # Path & symlink validation prior to token issuance or execution
        resolved_path: Optional[Path] = None
        target_str: Optional[str] = None
        if "path" in arguments and arguments["path"] is not None:
            resolved_path, block_reason = validate_safe_file_path(str(arguments["path"]))
            target_str = str(resolved_path) if resolved_path is not None else str(arguments["path"])
            if block_reason or resolved_path is None:
                # Consume any supplied token so a failed attempt cannot be replayed
                if approval_token:
                    with self._lock:
                        self._pending_approvals.pop(approval_token, None)
                self._write_audit_event(
                    event_type="PATH_BLOCKED",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason=block_reason or "Blocked unsafe file path.",
                    require_durable=True,
                )
                return ToolResult(success=False, output=None, error=block_reason or "Blocked unsafe file path.")

            if tool_name in ("read_file", "write_file", "delete_file") and resolved_path.exists() and resolved_path.is_dir():
                if approval_token:
                    with self._lock:
                        self._pending_approvals.pop(approval_token, None)
                return ToolResult(
                    success=False,
                    output=None,
                    error=f"Path is a directory, not a file: {resolved_path}",
                )

        is_destructive = bool(tool.is_dangerous or tool_name in ("delete_file", "write_file"))
        confirmed_exec = False

        if approval_token is not None:
            with self._lock:
                # Atomic single-use pop
                record = self._pending_approvals.pop(approval_token, None)
            if record is None:
                self._write_audit_event(
                    event_type="APPROVAL_TOKEN_INVALID",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason="Approval token is invalid or has already been consumed.",
                    require_durable=True,
                )
                return ToolResult(
                    success=False,
                    output=None,
                    error="Approval rejected: token is invalid or has already been consumed.",
                )

            if time.monotonic() > record.expires_at_mono:
                self._write_audit_event(
                    event_type="APPROVAL_EXPIRED",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason="Approval token expired before execution.",
                    require_durable=True,
                )
                return ToolResult(
                    success=False,
                    output=None,
                    error="Approval rejected: token has expired; please re-request confirmation.",
                )

            if record.tool_name != tool_name or not hmac.compare_digest(record.action_digest, action_digest):
                self._write_audit_event(
                    event_type="APPROVAL_MISMATCH_BLOCKED",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason="Operation or arguments changed after approval was granted.",
                    require_durable=True,
                )
                return ToolResult(
                    success=False,
                    output=None,
                    error="Approval rejected: operation or arguments changed after approval.",
                )

            if record.expected_resolved_path is not None and target_str != record.expected_resolved_path:
                self._write_audit_event(
                    event_type="PATH_BLOCKED",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason="Resolved target path changed after approval (possible symlink swap).",
                    require_durable=True,
                )
                return ToolResult(
                    success=False,
                    output=None,
                    error="Approval rejected: resolved target path changed after approval.",
                )

            if not self._write_audit_event(
                event_type="APPROVAL_GRANTED",
                tool_name=tool_name,
                operation=operation,
                target_path=target_str,
                action_digest=action_digest,
                outcome="approved",
                reason=f"Single-use approval verified for {operation}.",
                require_durable=True,
            ):
                return ToolResult(
                    success=False,
                    output=None,
                    error="Security audit log write failed; destructive operation blocked (fail-closed).",
                )
            confirmed_exec = True

        else:
            # Strict token enforcement blocks direct user_confirmed=True bypass for destructive/overwrite actions
            needs_overwrite_approval = (
                tool_name == "write_file" and resolved_path is not None and resolved_path.exists()
            )
            if self.strict_tokens and user_confirmed and (tool.is_dangerous or needs_overwrite_approval):
                self._write_audit_event(
                    event_type="APPROVAL_BYPASS_BLOCKED",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason="Direct user_confirmed=True bypass blocked under strict_tokens=True.",
                    require_durable=True,
                )
                return ToolResult(
                    success=False,
                    output=None,
                    error="Approval bypass blocked: single-use approval_token is required for this operation.",
                )

            if tool.is_dangerous and not user_confirmed:
                if tool_name == "delete_file" and resolved_path is not None and not resolved_path.exists():
                    return ToolResult(success=False, output=None, error=f"File not found: {arguments.get('path')}")
                prompt = (
                    f"Are you sure you want to PERMANENTLY delete '{target_str}'?"
                    if tool_name == "delete_file" and target_str
                    else f"Executing dangerous tool '{tool.name}' requires explicit user confirmation."
                )
                return self._issue_approval(
                    tool_name=tool_name,
                    arguments=arguments,
                    operation=operation,
                    confirmation_prompt=prompt,
                    resolved_path=resolved_path,
                )

            if needs_overwrite_approval and not user_confirmed:
                prompt = f"Overwrite existing file '{target_str}'? Confirm overwrite?"
                return self._issue_approval(
                    tool_name=tool_name,
                    arguments=arguments,
                    operation="overwrite",
                    confirmation_prompt=prompt,
                    resolved_path=resolved_path,
                )

            confirmed_exec = bool(user_confirmed)

        # Final path & symlink revalidation immediately before execution
        if "path" in arguments and arguments["path"] is not None:
            rechecked, re_block = validate_safe_file_path(str(arguments["path"]))
            if re_block or rechecked is None or (resolved_path is not None and str(rechecked) != str(resolved_path)):
                self._write_audit_event(
                    event_type="PATH_BLOCKED",
                    tool_name=tool_name,
                    operation=operation,
                    target_path=target_str,
                    action_digest=action_digest,
                    outcome="blocked",
                    reason=re_block or "Path failed final pre-execution revalidation.",
                    require_durable=True,
                )
                return ToolResult(success=False, output=None, error=re_block or "Path failed pre-execution validation.")

        try:
            res = tool.execute(user_confirmed=confirmed_exec, **arguments)
            if res.requires_confirmation and not res.approval_token and not confirmed_exec:
                return self._issue_approval(
                    tool_name=tool_name,
                    arguments=arguments,
                    operation=operation,
                    confirmation_prompt=res.confirmation_prompt or f"Confirm '{tool_name}' on '{target_str}'?",
                    resolved_path=resolved_path,
                )

            audit_ok = self._write_audit_event(
                event_type="EXECUTION_SUCCESS" if res.success else "EXECUTION_FAILED",
                tool_name=tool_name,
                operation=operation,
                target_path=target_str,
                action_digest=action_digest,
                outcome="success" if res.success else "failed",
                reason=res.error or f"Completed '{operation}' safely.",
                require_durable=is_destructive,
            )
            if is_destructive and not audit_ok:
                logger.error("Post-execution durable audit failed for %s on %s", tool_name, target_str)
            return res
        except Exception as e:
            logger.error("Error executing tool '%s': %s", tool_name, e)
            self._write_audit_event(
                event_type="EXECUTION_FAILED",
                tool_name=tool_name,
                operation=operation,
                target_path=target_str,
                action_digest=action_digest,
                outcome="failed",
                reason=str(e),
                require_durable=is_destructive,
            )
            return ToolResult(success=False, output=None, error=str(e))
