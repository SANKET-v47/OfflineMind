"""Comprehensive security, device access, permission, Android bridge, and recovery tests."""

from __future__ import annotations
import hashlib
import hmac
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from offlinemind.bridge.server import AndroidBridgeState, create_bridge_app, is_trusted_lan_client
from offlinemind.control.device_auth import DeviceAuthenticationManager
from offlinemind.control.emergency import DeviceDisconnectManager
from offlinemind.core.orchestrator import AssistantOrchestrator
from offlinemind.db.connection import DatabaseManager
from offlinemind.memory.memory_manager import MemoryManager
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.security.permissions import PermissionLevel
from offlinemind.tools.manager import ToolManager
from offlinemind.web.internet_manager import InternetManager


def _sign_headers(device_id: str, token: str, body: dict | None = None, nonce: str = "nonce_12345678", ts: str | None = None):
    raw = json.dumps(body).encode("utf-8") if body is not None else b""
    t = ts or str(time.time())
    sig = hmac.new(token.encode("utf-8"), f"{t}.{nonce}.".encode("utf-8") + raw, hashlib.sha256).hexdigest()
    return {
        "X-Device-Id": device_id,
        "Authorization": f"Bearer {token}",
        "X-Timestamp": t,
        "X-Nonce": nonce,
        "X-Signature": sig,
        "Content-Type": "application/json",
    }, raw


@pytest.fixture
def security_env():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        allowed_dir = tmp / "allowed_workspace"
        allowed_dir.mkdir()
        confidential_dir = allowed_dir / "private_vault"
        confidential_dir.mkdir()

        db = DatabaseManager(tmp / "sec_device.db")
        tm = ToolManager(db=db)
        tm.protector.set_permitted_roots([allowed_dir])

        auth_mgr = DeviceAuthenticationManager(db=db)
        disc_mgr = DeviceDisconnectManager()
        mem_mgr = MemoryManager(tmp / "mem")
        bridge_state = AndroidBridgeState(
            auth_mgr=auth_mgr,
            disconnect_mgr=disc_mgr,
            emergency_ctrl=tm.emergency_ctrl,
            protector=tm.protector,
            audit_logger=tm.audit_logger,
            memory_mgr=mem_mgr,
            lan_only=True,
        )
        tm.attach_bridge_state(bridge_state)
        app = create_bridge_app(bridge_state)
        client = TestClient(app)

        yield {
            "tmp": tmp,
            "allowed": allowed_dir,
            "confidential": confidential_dir,
            "db": db,
            "tm": tm,
            "auth": auth_mgr,
            "disc": disc_mgr,
            "mem": mem_mgr,
            "bridge": bridge_state,
            "client": client,
        }
        client.close()
        db.close()


def test_windows_app_launch_and_system_tools(security_env):
    tm: ToolManager = security_env["tm"]

    # System monitor (CPU, RAM, disk, time)
    sys_res = tm.execute("win_system_monitor", {})
    assert sys_res.success is True
    assert "cpu_percent" in sys_res.output
    assert "ram_total_gb" in sys_res.output

    # Process list excludes sensitive details
    proc_res = tm.execute("win_process_list", {"limit": 10})
    assert proc_res.success is True
    assert isinstance(proc_res.output, list)

    # Mocked safe Windows app launch succeeds
    with patch("subprocess.Popen") as mock_popen, patch("shutil.which", return_value="C:\\Windows\\System32\\notepad.exe"):
        res = tm.execute("win_app_launch", {"app_name": "notepad"})
        assert res.success is True
        mock_popen.assert_called_once()


def test_permitted_file_operations_and_level2_delete(security_env):
    tm: ToolManager = security_env["tm"]
    allowed: Path = security_env["allowed"]

    sample = allowed / "report.txt"
    sample.write_text("Project milestone notes.", encoding="utf-8")

    # Browse & search (Level 1 AUTO)
    browse_res = tm.execute("win_file_browse", {"directory": str(allowed)})
    assert browse_res.success is True
    assert any(i["name"] == "report.txt" for i in browse_res.output["items"])

    search_res = tm.execute("win_file_search", {"query": "report", "directory": str(allowed)})
    assert search_res.success is True
    assert any("report.txt" in p for p in search_res.output)

    # Organize folder (Level 1 AUTO)
    org_res = tm.execute("win_file_organize", {"action": "organize_folder", "source_path": str(allowed)})
    assert org_res.success is True
    organized_file = allowed / "Documents" / "report.txt"
    assert organized_file.exists()

    # Delete requires Level 2 approval
    del_pending = tm.execute("delete_file", {"path": str(organized_file)})
    assert del_pending.success is False
    assert del_pending.requires_confirmation is True
    assert del_pending.approval_request_id is not None

    # Execute after explicit user approval
    del_done = tm.execute_approved_request(del_pending.approval_request_id)
    assert del_done.success is True
    assert not organized_file.exists()


def test_protected_folders_blocked_and_default_deny(security_env):
    tm: ToolManager = security_env["tm"]
    tmp: Path = security_env["tmp"]
    allowed: Path = security_env["allowed"]
    confidential: Path = security_env["confidential"]

    # Built-in confidential directory inside allowed workspace
    secret_doc = confidential / "passport_scan.txt"
    secret_doc.write_text("Passport 123456", encoding="utf-8")

    # User-marked protected folder
    custom_prot = allowed / "hr_salaries"
    custom_prot.mkdir()
    (custom_prot / "payroll.txt").write_text("Salary 100000", encoding="utf-8")
    tm.protector.add_rule("folder", str(custom_prot), description="HR Confidential")

    # Outside permitted roots (default-deny)
    outside = tmp / "outside_file.txt"
    outside.write_text("Outside", encoding="utf-8")

    # Even with user_confirmed=True, protected resources MUST remain blocked
    for target in (secret_doc, custom_prot / "payroll.txt"):
        r1 = tm.execute("read_file", {"path": str(target)}, user_confirmed=True)
        r2 = tm.execute("delete_file", {"path": str(target)}, user_confirmed=True)
        r3 = tm.execute("win_file_browse", {"directory": str(target.parent)}, user_confirmed=True)
        assert r1.blocked is True and r1.success is False
        assert r2.blocked is True and r2.success is False
        assert r3.blocked is True and r3.success is False

    # Outside root blocked by win_file_browse default-deny
    r_out = tm.execute("win_file_browse", {"directory": str(tmp)})
    assert r_out.blocked is True and r_out.success is False

    # Indirect terminal command bypass attempt MUST be blocked
    r_cmd = tm.execute("win_terminal_command", {"command": f"Get-Content '{custom_prot / 'payroll.txt'}'"}, user_confirmed=True)
    assert r_cmd.blocked is True and r_cmd.success is False

    # Verify audit log recorded blocked attempts without leaking file contents
    blocked_logs = tm.audit_logger.get_blocked_events()
    assert len(blocked_logs) >= 4
    joined_logs = json.dumps(blocked_logs)
    assert "Passport 123456" not in joined_logs
    assert "Salary 100000" not in joined_logs


def test_banking_applications_and_urls_blocked(security_env):
    tm: ToolManager = security_env["tm"]

    # Desktop banking/payment apps blocked even if user_confirmed=True
    for app in ("gpay", "phonepe", "hdfc", "netbanking"):
        res = tm.execute("win_app_launch", {"app_name": app}, user_confirmed=True)
        assert res.blocked is True and res.success is False

    # Banking websites blocked
    url_res = tm.execute("win_open_website", {"url": "https://netbanking.hdfcbank.com/login"}, user_confirmed=True)
    assert url_res.blocked is True and url_res.success is False

    # Android banking/UPI packages blocked before dispatch
    for pkg in ("com.google.android.apps.nbu.paisa.user", "com.phonepe.app", "net.one97.paytm"):
        ares = tm.execute("android_app_launch", {"app_or_package": pkg}, user_confirmed=True)
        assert ares.blocked is True and ares.success is False


def test_passwords_otps_and_secrets_blocked_and_redacted(security_env):
    tm: ToolManager = security_env["tm"]
    allowed: Path = security_env["allowed"]

    env_file = allowed / ".env"
    env_file.write_text("OPENAI_API_KEY=sk-1234567890abcdefghijklmnop", encoding="utf-8")
    ssh_key = allowed / "id_rsa"
    ssh_key.write_text("-----BEGIN RSA PRIVATE KEY-----\nSECRET\n-----END RSA PRIVATE KEY-----", encoding="utf-8")

    assert tm.execute("read_file", {"path": str(env_file)}, user_confirmed=True).blocked is True
    assert tm.execute("read_file", {"path": str(ssh_key)}, user_confirmed=True).blocked is True
    assert tm.execute("win_app_launch", {"app_name": "bitwarden"}, user_confirmed=True).blocked is True
    assert tm.execute("win_terminal_command", {"command": "type .env"}, user_confirmed=True).blocked is True
    assert tm.execute("win_terminal_command", {"command": "cmdkey /list"}, user_confirmed=True).blocked is True

    # Sensitive text redaction removes OTPs, cards, keys, JWTs
    raw = "Your OTP is 482910 and API_KEY=supersecret99 and card 4111 2222 3333 4444"
    redacted = tm.protector.redact_sensitive_text(raw)
    assert "482910" not in redacted
    assert "supersecret99" not in redacted
    assert "4111 2222 3333 4444" not in redacted


def test_android_pairing_unauthorized_rejection_and_lan_security(security_env):
    client: TestClient = security_env["client"]
    auth: DeviceAuthenticationManager = security_env["auth"]
    bridge = security_env["bridge"]

    # 1. LAN IP enforcement check
    assert is_trusted_lan_client("127.0.0.1") is True
    assert is_trusted_lan_client("192.168.1.45") is True
    assert is_trusted_lan_client("8.8.8.8") is False

    # 2. Generate pairing PIN & request pairing
    pin_info = auth.generate_pairing_code()
    bad_pin = client.post("/api/v1/pair/request", json={"device_name": "Pixel 8", "pairing_code": "000000"})
    assert bad_pin.status_code == 400

    pair_resp = client.post("/api/v1/pair/request", json={
        "device_name": "Pixel 8",
        "platform": "android",
        "pairing_code": pin_info["pairing_code"],
        "capabilities": ["apps", "status"],
    })
    assert pair_resp.status_code == 200
    dev_id = pair_resp.json()["device_id"]
    assert pair_resp.json()["status"] == "PENDING"

    # 3. Approve device -> token hash stored, never plaintext
    token = auth.approve_device(dev_id)
    assert token is not None
    db_row = security_env["db"].fetchone("SELECT token_hash, token_salt FROM paired_devices WHERE device_id = ?;", (dev_id,))
    assert db_row["token_hash"] != token
    assert len(db_row["token_hash"]) == 64

    # 4. Unauthorized connection attempts MUST fail with 401
    assert client.get("/api/v1/device/commands/next").status_code == 401
    bad_hdrs, _ = _sign_headers(dev_id, "wrong_token_abc", nonce="nonce_bad_1111")
    assert client.get("/api/v1/device/commands/next", headers=bad_hdrs).status_code == 401

    # Tampered signature rejected
    hb_body = {"battery_percent": 82.0, "is_charging": False, "network_type": "Wi-Fi"}
    tampered_hdrs, raw = _sign_headers(dev_id, token, body=hb_body, nonce="nonce_tamper_111")
    tampered_hdrs["X-Signature"] = "0" * 64
    assert client.post("/api/v1/device/heartbeat", headers=tampered_hdrs, content=raw).status_code == 401

    # 5. Valid signed heartbeat succeeds & replay nonce is blocked
    good_hdrs, raw = _sign_headers(dev_id, token, body=hb_body, nonce="nonce_hb_111111")
    ok_hb = client.post("/api/v1/device/heartbeat", headers=good_hdrs, content=raw)
    assert ok_hb.status_code == 200
    replay_hb = client.post("/api/v1/device/heartbeat", headers=good_hdrs, content=raw)
    assert replay_hb.status_code == 401

    # 6. Android Share endpoint blocks OTPs and banking source apps
    otp_share = {"title": "SMS", "content": "Your OTP is 918273 for login.", "source_app": "com.android.messaging"}
    otp_hdrs, otp_raw = _sign_headers(dev_id, token, body=otp_share, nonce="nonce_otp_11111")
    assert client.post("/api/v1/device/share", headers=otp_hdrs, content=otp_raw).status_code == 403

    safe_share = {"title": "Study Note", "content": "Review SQLite WAL mode.", "source_app": "com.notes.app"}
    safe_hdrs, safe_raw = _sign_headers(dev_id, token, body=safe_share, nonce="nonce_safe_1111")
    assert client.post("/api/v1/device/share", headers=safe_hdrs, content=safe_raw).status_code == 200
    assert any("SQLite WAL mode" in str(v) for v in security_env["mem"].get_all_facts().values())

    # 7. Command enqueue -> poll -> result cycle works
    tm: ToolManager = security_env["tm"]
    q_res = tm.execute("android_notify", {"title": "Hello", "message": "Meeting at 3 PM"})
    assert q_res.success is True
    cmd_id = q_res.output["command_id"]

    poll_hdrs, _ = _sign_headers(dev_id, token, nonce="nonce_poll_1111")
    poll_resp = client.get("/api/v1/device/commands/next", headers=poll_hdrs)
    assert poll_resp.status_code == 200
    assert poll_resp.json()["command"]["command_id"] == cmd_id

    res_body = {"command_id": cmd_id, "success": True, "output": "Displayed"}
    res_hdrs, res_raw = _sign_headers(dev_id, token, body=res_body, nonce="nonce_res_11111")
    assert client.post("/api/v1/device/commands/result", headers=res_hdrs, content=res_raw).status_code == 200
    assert bridge.wait_for_result(cmd_id, timeout=1.0)["success"] is True

    # 8. Local TLS certificate generation succeeds
    cert_p, key_p = DeviceAuthenticationManager.ensure_local_tls_cert(security_env["tmp"] / "tls", san_ips=["192.168.1.50"])
    assert cert_p.exists() and key_p.exists()


def test_permission_revocation_and_emergency_stop(security_env):
    tm: ToolManager = security_env["tm"]
    client: TestClient = security_env["client"]
    auth: DeviceAuthenticationManager = security_env["auth"]

    # Immutable Level 3 cannot be downgraded
    assert tm.permission_mgr.set_level("banking_payment", PermissionLevel.AUTO) is False
    assert tm.permission_mgr.get_level("banking_payment") == PermissionLevel.BLOCKED

    # Revoke ordinary permission -> immediately blocked
    assert tm.permission_mgr.revoke_permission("open_settings") is True
    res = tm.execute("win_open_settings", {"page": "display"})
    assert res.blocked is True and res.success is False

    # Pair device, queue approval, then trigger Emergency Stop
    pin = auth.generate_pairing_code()["pairing_code"]
    _, _, dev_id = auth.request_pairing("Galaxy S24", "android", pin)
    token = auth.approve_device(dev_id)

    allowed: Path = security_env["allowed"]
    f = allowed / "tmp_del.txt"
    f.write_text("temp", encoding="utf-8")
    pending = tm.execute("delete_file", {"path": str(f)})
    assert pending.requires_confirmation is True

    # Trigger Emergency Stop
    tm.emergency_ctrl.trigger_emergency_stop("Unit test emergency")
    assert tm.approval_mgr.list_pending() == []
    assert tm.execute("win_system_monitor", {}).blocked is True

    # Bridge rejects authenticated requests during Emergency Stop (503)
    hdrs, _ = _sign_headers(dev_id, token, nonce="nonce_estop_111")
    assert client.get("/api/v1/device/commands/next", headers=hdrs).status_code == 503


def test_offline_operation_orchestrator_and_restart_recovery(security_env):
    tmp: Path = security_env["tmp"]
    db_path = tmp / "restart_sec.db"
    db1 = DatabaseManager(db_path)
    tm1 = ToolManager(db=db1)
    auth1 = DeviceAuthenticationManager(db=db1)

    tm1.protector.add_rule("folder", str(tmp / "secret_vault"), description="Vault")
    tm1.permission_mgr.revoke_permission("clipboard_read")
    pin = auth1.generate_pairing_code()["pairing_code"]
    _, _, dev_id = auth1.request_pairing("OnePlus 12", "android", pin)
    token = auth1.approve_device(dev_id)
    tm1.execute("win_reminder", {"action": "create", "title": "Submit lab report"})
    db1.close()

    # Re-open after simulated restart
    db2 = DatabaseManager(db_path)
    tm2 = ToolManager(db=db2)
    auth2 = DeviceAuthenticationManager(db=db2)

    assert tm2.permission_mgr.get_level("clipboard_read") == PermissionLevel.BLOCKED
    assert tm2.protector.is_path_protected(tmp / "secret_vault" / "doc.txt")[0] is True
    assert auth2.verify_bearer_token(dev_id, token) is True
    rems = tm2.execute("win_reminder", {"action": "list"})
    assert rems.success is True and any(r["title"] == "Submit lab report" for r in rems.output)

    # Orchestrator offline operation with blocked banking app & safe diagnostics
    net = InternetManager()
    net.set_force_offline(True)
    orch = AssistantOrchestrator(
        internet_manager=net,
        vector_store=LocalVectorStore(tmp / "vec.db"),
        memory_manager=MemoryManager(tmp / "mem2"),
        tool_manager=tm2,
        enable_background_harvester=False,
    )
    out_bank = "".join(orch.process_query_stream("open gpay", permit_web=False))
    assert "Blocked by Security Policy" in out_bank
    out_sys = "".join(orch.process_query_stream("check battery and ram", permit_web=False))
    assert "System Diagnostics" in out_sys
    db2.close()
