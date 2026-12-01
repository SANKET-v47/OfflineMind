"""Emergency Stop Controller and Device Disconnect Manager."""

from __future__ import annotations
import logging
import threading
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class EmergencyStopController:
    """Global kill switch and pause controller halting all autonomous device actions immediately."""

    def __init__(self):
        self._lock = threading.RLock()
        self._emergency_stopped = False
        self._paused = False
        self._stop_reason: Optional[str] = None
        self._stopped_at: Optional[str] = None
        self._on_emergency_cbs: List[Callable[[], None]] = []

    @property
    def is_stopped(self) -> bool:
        with self._lock:
            return self._emergency_stopped

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def register_on_stop(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._on_emergency_cbs.append(callback)

    def trigger_emergency_stop(self, reason: str = "User triggered Emergency Stop") -> None:
        with self._lock:
            self._emergency_stopped = True
            self._paused = True
            self._stop_reason = reason
            self._stopped_at = datetime.now(timezone.utc).isoformat()
            callbacks = list(self._on_emergency_cbs)
        logger.warning("EMERGENCY STOP ACTIVATED: %s", reason)
        for cb in callbacks:
            try:
                cb()
            except Exception as e:
                logger.error("Error in emergency stop callback: %s", e)

    def reset_emergency_stop(self) -> None:
        with self._lock:
            self._emergency_stopped = False
            self._paused = False
            self._stop_reason = None
            self._stopped_at = None
        logger.info("Emergency stop cleared by user.")

    def pause(self) -> None:
        with self._lock:
            self._paused = True
        logger.info("Assistant device control paused by user.")

    def resume(self) -> bool:
        with self._lock:
            if self._emergency_stopped:
                return False
            self._paused = False
        logger.info("Assistant device control resumed by user.")
        return True

    def can_execute(self) -> Tuple[bool, Optional[str]]:
        with self._lock:
            if self._emergency_stopped:
                return False, f"Blocked by Emergency Stop ({self._stop_reason or 'Active'}). Reset Emergency Stop to continue."
            if self._paused:
                return False, "Assistant device control is currently paused by user."
            return True, None

    def get_status(self) -> Dict[str, object]:
        with self._lock:
            return {
                "emergency_stopped": self._emergency_stopped,
                "paused": self._paused,
                "stop_reason": self._stop_reason,
                "stopped_at": self._stopped_at,
            }


class DeviceDisconnectManager:
    """Tracks active device sessions and supports instant disconnection."""

    def __init__(self):
        self._lock = threading.RLock()
        self._active_sessions: Dict[str, Dict[str, str]] = {}
        self._on_disconnect_cbs: List[Callable[[str], None]] = []

    def register_on_disconnect(self, callback: Callable[[str], None]) -> None:
        with self._lock:
            self._on_disconnect_cbs.append(callback)

    def mark_connected(self, device_id: str, device_name: str, platform: str, ip_address: str = "") -> None:
        with self._lock:
            self._active_sessions[device_id] = {
                "device_id": device_id,
                "device_name": device_name,
                "platform": platform,
                "ip_address": ip_address,
                "connected_at": datetime.now(timezone.utc).isoformat(),
                "last_seen": datetime.now(timezone.utc).isoformat(),
            }

    def touch(self, device_id: str) -> None:
        with self._lock:
            if device_id in self._active_sessions:
                self._active_sessions[device_id]["last_seen"] = datetime.now(timezone.utc).isoformat()

    def disconnect_device(self, device_id: str) -> bool:
        with self._lock:
            existed = device_id in self._active_sessions
            self._active_sessions.pop(device_id, None)
            callbacks = list(self._on_disconnect_cbs)
        for cb in callbacks:
            try:
                cb(device_id)
            except Exception as e:
                logger.error("Error in disconnect callback: %s", e)
        return existed

    def disconnect_all(self) -> int:
        with self._lock:
            ids = list(self._active_sessions.keys())
        count = 0
        for did in ids:
            if self.disconnect_device(did):
                count += 1
        return count

    def is_connected(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._active_sessions

    def list_connected(self) -> List[Dict[str, str]]:
        with self._lock:
            return list(self._active_sessions.values())
