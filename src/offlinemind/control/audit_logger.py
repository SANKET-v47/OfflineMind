"""Sanitized Activity Audit Logger recording all device actions and blocked attempts without secrets."""

from __future__ import annotations
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from offlinemind.db.connection import DatabaseManager
from offlinemind.security.protected_resources import ProtectedResourcesManager

logger = logging.getLogger(__name__)


class ActivityAuditLogger:
    """Records device actions and blocked access attempts safely without storing sensitive content."""

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        protector: Optional[ProtectedResourcesManager] = None,
    ):
        self.db = db
        self.protector = protector or ProtectedResourcesManager(db=db)
        self._in_memory_logs: List[Dict[str, Any]] = []

    def log_event(
        self,
        device_target: str,
        tool_name: str,
        action: str,
        permission_level: str,
        outcome: str,  # ALLOWED, ASK_PENDING, APPROVED, DENIED, BLOCKED, ERROR, EMERGENCY_STOPPED
        rule_matched: Optional[str] = None,
        summary: str = "",
    ) -> Dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        safe_summary = self.protector.redact_sensitive_text(summary)[:500]
        safe_rule = self.protector.redact_sensitive_text(rule_matched or "")[:200] or None

        entry = {
            "timestamp": ts,
            "device_target": device_target,
            "tool_name": tool_name,
            "action": action,
            "permission_level": permission_level,
            "outcome": outcome,
            "rule_matched": safe_rule,
            "summary": safe_summary,
        }
        self._in_memory_logs.append(entry)
        if len(self._in_memory_logs) > 500:
            self._in_memory_logs.pop(0)

        if self.db is not None:
            try:
                with self.db.transaction() as conn:
                    conn.execute(
                        """INSERT INTO device_audit_logs (
                            timestamp, device_target, tool_name, action,
                            permission_level, outcome, rule_matched, summary
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);""",
                        (
                            ts,
                            device_target,
                            tool_name,
                            action,
                            permission_level,
                            outcome,
                            safe_rule,
                            safe_summary,
                        ),
                    )
            except Exception as e:
                logger.error("Failed to persist device audit log: %s", e)

        return entry

    def get_recent_logs(self, limit: int = 50, outcome_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        if self.db is not None:
            if outcome_filter:
                rows = self.db.fetchall(
                    "SELECT * FROM device_audit_logs WHERE outcome = ? ORDER BY log_id DESC LIMIT ?;",
                    (outcome_filter, limit),
                )
            else:
                rows = self.db.fetchall(
                    "SELECT * FROM device_audit_logs ORDER BY log_id DESC LIMIT ?;",
                    (limit,),
                )
            return [dict(r) for r in rows]

        logs = list(reversed(self._in_memory_logs))
        if outcome_filter:
            logs = [l for l in logs if l["outcome"] == outcome_filter]
        return logs[:limit]

    def get_blocked_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.get_recent_logs(limit=limit, outcome_filter="BLOCKED")
