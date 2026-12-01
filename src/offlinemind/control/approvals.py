"""User Approval Manager for Level 2 (ASK_BEFORE_ACTION) operations."""

from __future__ import annotations
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from offlinemind.db.connection import DatabaseManager
from offlinemind.security.protected_resources import ProtectedResourcesManager

logger = logging.getLogger(__name__)


class UserApprovalManager:
    """Queues, approves, denies, and expires Level 2 user confirmation requests."""

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        protector: Optional[ProtectedResourcesManager] = None,
        default_ttl_seconds: int = 300,
    ):
        self.db = db
        self.protector = protector or ProtectedResourcesManager(db=db)
        self.default_ttl_seconds = default_ttl_seconds
        self._requests: Dict[str, Dict[str, Any]] = {}
        if self.db is not None:
            self._load_pending()

    def _load_pending(self) -> None:
        assert self.db is not None
        rows = self.db.fetchall("SELECT * FROM approval_requests WHERE status = 'PENDING';")
        for r in rows:
            self._requests[r["request_id"]] = dict(r)

    def create_request(
        self,
        tool_name: str,
        action_summary: str,
        arguments: Optional[Dict[str, Any]] = None,
        permission_level: str = "ASK_BEFORE_ACTION",
        device_id: str = "windows",
    ) -> Dict[str, Any]:
        req_id = f"apr_{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=self.default_ttl_seconds)

        safe_summary = self.protector.redact_sensitive_text(action_summary)
        redacted_args = self.protector.redact_sensitive_text(json.dumps(arguments or {}, default=str))

        req = {
            "request_id": req_id,
            "device_id": device_id,
            "tool_name": tool_name,
            "action_summary": safe_summary,
            "arguments_redacted": redacted_args,
            "raw_arguments": dict(arguments or {}),
            "permission_level": permission_level,
            "status": "PENDING",
            "created_at": now.isoformat(),
            "resolved_at": None,
            "expires_at": expires.isoformat(),
        }
        self._requests[req_id] = req

        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    """INSERT INTO approval_requests (
                        request_id, device_id, tool_name, action_summary,
                        arguments_redacted, permission_level, status, created_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?, ?);""",
                    (
                        req_id, device_id, tool_name, safe_summary,
                        redacted_args, permission_level, req["created_at"], req["expires_at"],
                    ),
                )
        return req

    def approve(self, request_id: str) -> Optional[Dict[str, Any]]:
        return self._resolve(request_id, "APPROVED")

    def deny(self, request_id: str) -> Optional[Dict[str, Any]]:
        return self._resolve(request_id, "DENIED")

    def _resolve(self, request_id: str, new_status: str) -> Optional[Dict[str, Any]]:
        req = self._requests.get(request_id)
        if not req:
            if self.db is not None:
                row = self.db.fetchone("SELECT * FROM approval_requests WHERE request_id = ?;", (request_id,))
                if row:
                    req = dict(row)
                    self._requests[request_id] = req
        if not req or req["status"] != "PENDING":
            return None

        now_iso = datetime.now(timezone.utc).isoformat()
        req["status"] = new_status
        req["resolved_at"] = now_iso

        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE approval_requests SET status = ?, resolved_at = ? WHERE request_id = ?;",
                    (new_status, now_iso, request_id),
                )
        return req

    def get_request(self, request_id: str) -> Optional[Dict[str, Any]]:
        return self._requests.get(request_id)

    def list_pending(self) -> List[Dict[str, Any]]:
        now = datetime.now(timezone.utc)
        pending: List[Dict[str, Any]] = []
        for req_id, req in list(self._requests.items()):
            if req["status"] == "PENDING":
                exp = req.get("expires_at")
                if exp:
                    try:
                        if datetime.fromisoformat(exp) < now:
                            self._resolve(req_id, "EXPIRED")
                            continue
                    except Exception:
                        pass
                pending.append(req)
        return sorted(pending, key=lambda r: r["created_at"], reverse=True)

    def cancel_all_pending(self) -> int:
        """Cancels all pending approvals (e.g., on Emergency Stop)."""
        count = 0
        for req_id, req in list(self._requests.items()):
            if req["status"] == "PENDING":
                self._resolve(req_id, "CANCELLED")
                count += 1
        return count
