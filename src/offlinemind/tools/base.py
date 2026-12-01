"""Tool base contract and execution results."""

from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional


class ToolResult:
    """Standardized output of a tool execution."""

    def __init__(
        self,
        success: bool,
        output: Any,
        error: Optional[str] = None,
        requires_confirmation: bool = False,
        confirmation_prompt: Optional[str] = None,
        approval_token: Optional[str] = None,
        approval_expires_at: Optional[str] = None,
        operation_summary: Optional[Dict[str, Any]] = None,
    ):
        self.success = success
        self.output = output
        self.error = error
        self.requires_confirmation = requires_confirmation
        self.confirmation_prompt = confirmation_prompt
        self.approval_token = approval_token
        self.approval_expires_at = approval_expires_at
        self.operation_summary = operation_summary

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "requires_confirmation": self.requires_confirmation,
        }
        if self.approval_expires_at is not None:
            data["approval_expires_at"] = self.approval_expires_at
        if self.operation_summary is not None:
            data["operation_summary"] = self.operation_summary
        return data

    def __repr__(self) -> str:
        return f"<ToolResult success={self.success} output='{str(self.output)[:50]}'>"


class Tool(ABC):
    """Abstract interface for assistant-callable tools."""

    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        pass

    @property
    def is_dangerous(self) -> bool:
        """Dangerous tools require explicit human confirmation before execution."""
        return False

    @abstractmethod
    def execute(self, **kwargs: Any) -> ToolResult:
        pass
