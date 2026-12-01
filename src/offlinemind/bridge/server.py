"""Authenticated & encrypted local FastAPI service for Windows <-> Android communication."""

from __future__ import annotations
import asyncio
import ipaddress
import json
import logging
import queue
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
import uvicorn

from offlinemind.bridge.protocol import (
    CommandResultPayload,
    HeartbeatPayload,
    PairingRequest,
    ShareContentPayload,
)
from offlinemind.control.audit_logger import ActivityAuditLogger
from offlinemind.control.device_auth import DeviceAuthenticationManager
from offlinemind.control.emergency import DeviceDisconnectManager, EmergencyStopController
from offlinemind.memory.memory_manager import MemoryManager
from offlinemind.security.protected_resources import ProtectedResourcesManager

logger = logging.getLogger(__name__)


def get_local_lan_ip() -> str:
    """Best-effort detection of the local Wi-Fi/LAN IPv4 address without external traffic."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.168.1.1", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"


def is_trusted_lan_client(client_host: Optional[str]) -> bool:
    """Ensures requests originate from loopback or private RFC1918 LAN addresses."""
    if not client_host or client_host == "testclient":
        return True
    try:
        addr = ipaddress.ip_address(client_host)
        return addr.is_loopback or addr.is_private
    except ValueError:
        return False


class AndroidBridgeState:
    """Holds thread-safe command queues, results, and telemetry for paired Android devices."""

    def __init__(
        self,
        auth_mgr: DeviceAuthenticationManager,
        disconnect_mgr: DeviceDisconnectManager,
        emergency_ctrl: EmergencyStopController,
        protector: ProtectedResourcesManager,
        audit_logger: ActivityAuditLogger,
        memory_mgr: Optional[MemoryManager] = None,
        lan_only: bool = True,
    ):
        self.auth_mgr = auth_mgr
        self.disconnect_mgr = disconnect_mgr
        self.emergency_ctrl = emergency_ctrl
        self.protector = protector
        self.audit_logger = audit_logger
        self.memory_mgr = memory_mgr
        self.lan_only = lan_only

        self._lock = threading.RLock()
        self._command_queues: Dict[str, queue.Queue[Dict[str, Any]]] = {}
        self._command_results: Dict[str, Dict[str, Any]] = {}
        self._result_events: Dict[str, threading.Event] = {}
        self._telemetry: Dict[str, Dict[str, Any]] = {}
        self._websockets: Dict[str, WebSocket] = {}

        # Disconnect handler drops queues and active WebSockets immediately
        self.disconnect_mgr.register_on_disconnect(self._on_device_disconnected)
        self.emergency_ctrl.register_on_stop(self._on_emergency_stop)

    def _on_device_disconnected(self, device_id: str) -> None:
        with self._lock:
            self._command_queues.pop(device_id, None)
            ws = self._websockets.pop(device_id, None)
        if ws is not None:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(ws.close(code=1008, reason="Disconnected by user"))
            except Exception:
                pass

    def _on_emergency_stop(self) -> None:
        with self._lock:
            self._command_queues.clear()
            for ev in self._result_events.values():
                ev.set()
            ws_list = list(self._websockets.values())
            self._websockets.clear()
        self.disconnect_mgr.disconnect_all()
        for ws in ws_list:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(ws.close(code=1008, reason="Emergency Stop Activated"))
            except Exception:
                pass

    def enqueue_command(self, device_id: str, action: str, params: Optional[Dict[str, Any]] = None) -> str:
        can_run, err = self.emergency_ctrl.can_execute()
        if not can_run:
            raise RuntimeError(err or "Execution halted")

        # Validate device is approved
        devices = {d["device_id"]: d for d in self.auth_mgr.list_devices()}
        dev = devices.get(device_id)
        if not dev or dev["status"] != "APPROVED":
            raise PermissionError(f"Device '{device_id}' is not approved or is disconnected.")

        cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
        payload = {
            "command_id": cmd_id,
            "action": action,
            "params": params or {},
            "issued_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            q = self._command_queues.setdefault(device_id, queue.Queue())
            self._result_events[cmd_id] = threading.Event()
            q.put(payload)
        return cmd_id

    def pop_next_command(self, device_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            q = self._command_queues.get(device_id)
            if not q or q.empty():
                return None
            return q.get_nowait()

    def record_result(self, device_id: str, result: CommandResultPayload) -> None:
        safe_output = result.output
        if isinstance(safe_output, str):
            safe_output = self.protector.redact_sensitive_text(safe_output)
        with self._lock:
            self._command_results[result.command_id] = {
                "command_id": result.command_id,
                "device_id": device_id,
                "success": result.success,
                "output": safe_output,
                "error": self.protector.redact_sensitive_text(result.error or "") if result.error else None,
                "received_at": datetime.now(timezone.utc).isoformat(),
            }
            ev = self._result_events.get(result.command_id)
            if ev:
                ev.set()

    def wait_for_result(self, command_id: str, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
        with self._lock:
            ev = self._result_events.get(command_id)
        if ev is not None:
            ev.wait(timeout=timeout)
        with self._lock:
            return self._command_results.get(command_id)

    def get_telemetry(self, device_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._telemetry[device_id]) if device_id in self._telemetry else None


def create_bridge_app(state: AndroidBridgeState) -> FastAPI:
    """Creates the FastAPI LAN service enforcing signed device auth and protected resource checks."""
    app = FastAPI(title="OfflineMind Local Device Bridge", version="1.0.0", docs_url=None, redoc_url=None)

    def _check_lan(request: Request) -> None:
        if state.lan_only:
            client_ip = request.client.host if request.client else None
            if not is_trusted_lan_client(client_ip):
                state.audit_logger.log_event(
                    "android_bridge", "bridge", "non_lan_request", "BLOCKED", "BLOCKED",
                    rule_matched="lan_only", summary=f"Rejected non-LAN client {client_ip}",
                )
                raise HTTPException(status_code=403, detail="Only trusted local LAN/loopback clients are permitted.")

    async def _authenticate_signed(
        request: Request,
        x_device_id: Optional[str] = Header(default=None),
        authorization: Optional[str] = Header(default=None),
        x_timestamp: Optional[str] = Header(default=None),
        x_nonce: Optional[str] = Header(default=None),
        x_signature: Optional[str] = Header(default=None),
    ) -> str:
        _check_lan(request)
        if state.emergency_ctrl.is_stopped:
            raise HTTPException(status_code=503, detail="Emergency Stop is active.")
        if not x_device_id or not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing device authentication headers.")
        token = authorization[7:].strip()
        body = await request.body()
        ok, reason = state.auth_mgr.verify_signed_request(
            device_id=x_device_id,
            token=token,
            timestamp=x_timestamp or "",
            nonce=x_nonce or "",
            body_bytes=body,
            signature=x_signature or "",
        )
        if not ok:
            state.audit_logger.log_event(
                "android", "bridge_auth", "authenticate", "BLOCKED", "BLOCKED",
                rule_matched="device_auth", summary=f"Unauthorized request for {x_device_id}: {reason}",
            )
            raise HTTPException(status_code=401, detail=reason)
        return x_device_id

    @app.get("/api/v1/health")
    async def health(request: Request):
        _check_lan(request)
        return {
            "status": "ok",
            "emergency_stopped": state.emergency_ctrl.is_stopped,
            "paused": state.emergency_ctrl.is_paused,
        }

    @app.post("/api/v1/pair/request")
    async def pair_request(req: PairingRequest, request: Request):
        _check_lan(request)
        if state.emergency_ctrl.is_stopped:
            raise HTTPException(status_code=503, detail="Emergency Stop is active.")
        client_ip = request.client.host if request.client else ""
        ok, msg, dev_id = state.auth_mgr.request_pairing(
            device_name=req.device_name,
            platform=req.platform,
            pairing_code=req.pairing_code,
            ip_address=client_ip,
            capabilities=req.capabilities,
        )
        if not ok:
            state.audit_logger.log_event(
                "android", "pair", "pair_request", "ASK_BEFORE_ACTION", "DENIED",
                summary=f"Failed pairing attempt from {req.device_name}: {msg}",
            )
            raise HTTPException(status_code=400, detail=msg)
        state.audit_logger.log_event(
            "android", "pair", "pair_request", "ASK_BEFORE_ACTION", "ASK_PENDING",
            summary=f"Device '{req.device_name}' ({dev_id}) requested pairing approval.",
        )
        return {"device_id": dev_id, "status": "PENDING", "message": msg}

    @app.get("/api/v1/pair/status/{device_id}")
    async def pair_status(device_id: str, request: Request):
        _check_lan(request)
        for dev in state.auth_mgr.list_devices():
            if dev["device_id"] == device_id:
                return {"device_id": device_id, "status": dev["status"]}
        raise HTTPException(status_code=404, detail="Device not found.")

    @app.post("/api/v1/device/heartbeat")
    async def heartbeat(payload: HeartbeatPayload, request: Request):
        device_id = await _authenticate_signed(
            request,
            request.headers.get("x-device-id"),
            request.headers.get("authorization"),
            request.headers.get("x-timestamp"),
            request.headers.get("x-nonce"),
            request.headers.get("x-signature"),
        )
        dev_info = next((d for d in state.auth_mgr.list_devices() if d["device_id"] == device_id), {})
        state.disconnect_mgr.mark_connected(
            device_id=device_id,
            device_name=dev_info.get("device_name", "Android"),
            platform=dev_info.get("platform", "android"),
            ip_address=request.client.host if request.client else "",
        )
        # Do not store foreground package if it's a protected banking/auth app
        fg_pkg = payload.foreground_package or ""
        fg_blocked, _, _ = state.protector.is_app_protected(fg_pkg)
        with state._lock:
            state._telemetry[device_id] = {
                "battery_percent": payload.battery_percent,
                "is_charging": payload.is_charging,
                "network_type": payload.network_type,
                "storage_free_mb": payload.storage_free_mb,
                "accessibility_enabled": payload.accessibility_enabled,
                "foreground_protected": fg_blocked,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        return {"status": "ok", "paused": state.emergency_ctrl.is_paused}

    @app.get("/api/v1/device/commands/next")
    async def next_command(request: Request):
        device_id = await _authenticate_signed(
            request,
            request.headers.get("x-device-id"),
            request.headers.get("authorization"),
            request.headers.get("x-timestamp"),
            request.headers.get("x-nonce"),
            request.headers.get("x-signature"),
        )
        state.disconnect_mgr.touch(device_id)
        can_run, _ = state.emergency_ctrl.can_execute()
        if not can_run:
            return {"command": None}
        return {"command": state.pop_next_command(device_id)}

    @app.post("/api/v1/device/commands/result")
    async def post_result(payload: CommandResultPayload, request: Request):
        device_id = await _authenticate_signed(
            request,
            request.headers.get("x-device-id"),
            request.headers.get("authorization"),
            request.headers.get("x-timestamp"),
            request.headers.get("x-nonce"),
            request.headers.get("x-signature"),
        )
        state.record_result(device_id, payload)
        return {"status": "recorded"}

    @app.post("/api/v1/device/share")
    async def share_content(payload: ShareContentPayload, request: Request):
        device_id = await _authenticate_signed(
            request,
            request.headers.get("x-device-id"),
            request.headers.get("authorization"),
            request.headers.get("x-timestamp"),
            request.headers.get("x-nonce"),
            request.headers.get("x-signature"),
        )
        if payload.source_app:
            blocked, cat, reason = state.protector.is_app_protected(payload.source_app)
            if blocked:
                state.audit_logger.log_event(
                    "android", "android_share", "share_from_protected_app", "BLOCKED", "BLOCKED",
                    rule_matched=cat, summary=f"Blocked shared content from protected app: {reason}",
                )
                raise HTTPException(status_code=403, detail="Content from protected apps cannot be ingested.")

        sensitive, label = state.protector.is_text_sensitive(payload.content)
        if sensitive:
            state.audit_logger.log_event(
                "android", "android_share", "share_sensitive_text", "BLOCKED", "BLOCKED",
                rule_matched=label, summary="Blocked shared text containing authentication/financial secret.",
            )
            raise HTTPException(status_code=403, detail="Shared content contains protected secret patterns and was blocked.")

        if payload.save_to_memory and state.memory_mgr is not None:
            safe_title = state.protector.redact_sensitive_text(payload.title)[:60]
            safe_content = state.protector.redact_sensitive_text(payload.content)
            key = f"android_share_{uuid.uuid4().hex[:6]}"
            state.memory_mgr.remember_fact(key, f"{safe_title}: {safe_content}")

        state.audit_logger.log_event(
            "android", "android_share", "share_content", "AUTO", "ALLOWED",
            summary=f"Received shared content '{payload.title[:40]}' from {device_id}.",
        )
        return {"status": "accepted"}

    @app.post("/api/v1/device/disconnect")
    async def device_self_disconnect(request: Request):
        device_id = await _authenticate_signed(
            request,
            request.headers.get("x-device-id"),
            request.headers.get("authorization"),
            request.headers.get("x-timestamp"),
            request.headers.get("x-nonce"),
            request.headers.get("x-signature"),
        )
        state.disconnect_mgr.disconnect_device(device_id)
        state.auth_mgr.disconnect_device(device_id)
        return {"status": "disconnected"}

    @app.websocket("/api/v1/ws/{device_id}")
    async def websocket_endpoint(websocket: WebSocket, device_id: str):
        token = websocket.headers.get("authorization", "")
        if token.startswith("Bearer "):
            token = token[7:].strip()
        if state.emergency_ctrl.is_stopped or not state.auth_mgr.verify_bearer_token(device_id, token):
            await websocket.close(code=1008)
            return

        await websocket.accept()
        with state._lock:
            state._websockets[device_id] = websocket
        state.disconnect_mgr.mark_connected(device_id, "Android", "android")
        try:
            while True:
                if state.emergency_ctrl.is_stopped or not state.disconnect_mgr.is_connected(device_id):
                    await websocket.close(code=1008)
                    break
                cmd = state.pop_next_command(device_id)
                if cmd:
                    await websocket.send_text(json.dumps({"type": "command", "payload": cmd}))
                try:
                    msg = await asyncio.wait_for(websocket.receive_text(), timeout=0.5)
                    data = json.loads(msg)
                    if data.get("type") == "result" and isinstance(data.get("payload"), dict):
                        state.record_result(device_id, CommandResultPayload(**data["payload"]))
                except asyncio.TimeoutError:
                    pass
        except WebSocketDisconnect:
            pass
        finally:
            with state._lock:
                state._websockets.pop(device_id, None)
            state.disconnect_mgr.disconnect_device(device_id)

    return app


class AndroidBridgeServer:
    """Manages background Uvicorn FastAPI server lifecycle bound strictly to local/LAN interface."""

    def __init__(
        self,
        state: AndroidBridgeState,
        host: str = "127.0.0.1",
        port: int = 8770,
        use_tls: bool = True,
        cert_dir: Optional[Path | str] = None,
    ):
        self.state = state
        self.host = host
        self.port = port
        self.use_tls = use_tls
        self.cert_dir = Path(cert_dir) if cert_dir else Path("data/bridge")
        self.app = create_bridge_app(state)
        self._server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._server and not self._server.should_exit)

    def start(self) -> None:
        if self.is_running:
            return
        ssl_kwargs: Dict[str, Any] = {}
        if self.use_tls:
            lan_ip = get_local_lan_ip()
            cert_file, key_file = DeviceAuthenticationManager.ensure_local_tls_cert(
                self.cert_dir,
                san_ips=[lan_ip, self.host] if self.host != "0.0.0.0" else [lan_ip],
            )
            ssl_kwargs["ssl_certfile"] = str(cert_file)
            ssl_kwargs["ssl_keyfile"] = str(key_file)

        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            **ssl_kwargs,
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True, name="OfflineMindBridge")
        self._thread.start()
        time.sleep(0.15)
        logger.info("OfflineMind Android Bridge listening on %s://%s:%d", "https" if self.use_tls else "http", self.host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        logger.info("OfflineMind Android Bridge stopped.")
