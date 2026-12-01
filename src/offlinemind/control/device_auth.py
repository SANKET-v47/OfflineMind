"""Device Authentication Manager: pairing codes, salted hashed tokens, HMAC verification, and TLS cert generation."""

from __future__ import annotations
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from offlinemind.db.connection import DatabaseManager

logger = logging.getLogger(__name__)


class DeviceAuthenticationManager:
    """Handles secure LAN device pairing, hashed token storage, HMAC signing, and revocation."""

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        pairing_ttl_seconds: int = 300,
    ):
        self.db = db
        self.pairing_ttl_seconds = pairing_ttl_seconds
        self._pairing_codes: Dict[str, Dict[str, Any]] = {}
        self._devices: Dict[str, Dict[str, Any]] = {}
        self._seen_nonces: Dict[str, float] = {}
        if self.db is not None:
            self._load_devices_from_db()

    def _load_devices_from_db(self) -> None:
        assert self.db is not None
        rows = self.db.fetchall("SELECT * FROM paired_devices;")
        for r in rows:
            self._devices[r["device_id"]] = dict(r)

    @staticmethod
    def _hash_token(token: str, salt: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", token.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()

    def generate_pairing_code(self) -> Dict[str, str]:
        """Generates a short-lived 6-digit pairing PIN displayed to the desktop user."""
        code = f"{secrets.randbelow(900000) + 100000}"
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=self.pairing_ttl_seconds)
        self._pairing_codes[code] = {
            "code": code,
            "created_at": now.isoformat(),
            "expires_at": expires.isoformat(),
            "used": False,
        }
        return {"pairing_code": code, "expires_at": expires.isoformat()}

    def request_pairing(
        self,
        device_name: str,
        platform: str,
        pairing_code: str,
        ip_address: str = "",
        capabilities: Optional[List[str]] = None,
    ) -> Tuple[bool, str, Optional[str]]:
        """Registers a new pairing request in PENDING state pending explicit desktop user approval."""
        clean_code = (pairing_code or "").strip()
        pin_info = self._pairing_codes.get(clean_code)
        if not pin_info or pin_info["used"]:
            return False, "Invalid or already used pairing code.", None
        if datetime.fromisoformat(pin_info["expires_at"]) < datetime.now(timezone.utc):
            return False, "Pairing code expired.", None

        pin_info["used"] = True
        device_id = f"dev_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        caps_json = json.dumps(capabilities or [])

        record = {
            "device_id": device_id,
            "device_name": (device_name or "Android Device").strip()[:80],
            "platform": (platform or "android").strip().lower(),
            "token_hash": "",
            "token_salt": "",
            "status": "PENDING",
            "ip_address": ip_address,
            "capabilities": caps_json,
            "created_at": now,
            "last_seen_at": now,
            "approved_at": None,
            "revoked_at": None,
        }
        self._devices[device_id] = record
        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    """INSERT INTO paired_devices (
                        device_id, device_name, platform, token_hash, token_salt,
                        status, ip_address, capabilities, created_at, last_seen_at
                    ) VALUES (?, ?, ?, '', '', 'PENDING', ?, ?, ?, ?);""",
                    (
                        device_id, record["device_name"], record["platform"],
                        ip_address, caps_json, now, now,
                    ),
                )
        logger.info("New pairing request from '%s' (%s) -> PENDING user approval.", record["device_name"], device_id)
        return True, "Pairing request created. Awaiting desktop user approval.", device_id

    def approve_device(self, device_id: str) -> Optional[str]:
        """Approves a pending device and issues a one-time plaintext token (only hash is stored)."""
        rec = self._devices.get(device_id)
        if not rec or rec["status"] == "REVOKED":
            return None

        raw_token = secrets.token_urlsafe(32)
        salt = secrets.token_hex(16)
        token_hash = self._hash_token(raw_token, salt)
        now = datetime.now(timezone.utc).isoformat()

        rec["token_hash"] = token_hash
        rec["token_salt"] = salt
        rec["status"] = "APPROVED"
        rec["approved_at"] = now
        rec["last_seen_at"] = now

        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    """UPDATE paired_devices SET
                        token_hash = ?, token_salt = ?, status = 'APPROVED',
                        approved_at = ?, last_seen_at = ?
                       WHERE device_id = ?;""",
                    (token_hash, salt, now, now, device_id),
                )
        logger.info("Approved device '%s' (%s).", rec["device_name"], device_id)
        return raw_token

    def disconnect_device(self, device_id: str) -> bool:
        """Marks device DISCONNECTED and clears token hash until re-approved."""
        return self._set_device_status(device_id, "DISCONNECTED")

    def revoke_device(self, device_id: str) -> bool:
        """Permanently revokes device access and deletes stored token hash."""
        return self._set_device_status(device_id, "REVOKED")

    def _set_device_status(self, device_id: str, status: str) -> bool:
        rec = self._devices.get(device_id)
        if not rec:
            return False
        now = datetime.now(timezone.utc).isoformat()
        rec["status"] = status
        rec["token_hash"] = ""
        rec["token_salt"] = ""
        rec["revoked_at"] = now
        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    """UPDATE paired_devices SET
                        status = ?, token_hash = '', token_salt = '', revoked_at = ?
                       WHERE device_id = ?;""",
                    (status, now, device_id),
                )
        logger.info("Device '%s' status set to %s.", device_id, status)
        return True

    def verify_bearer_token(self, device_id: str, token: str) -> bool:
        rec = self._devices.get(device_id)
        if not rec or rec.get("status") != "APPROVED" or not token:
            return False
        stored_hash = rec.get("token_hash", "")
        salt = rec.get("token_salt", "")
        if not stored_hash or not salt:
            return False
        candidate = self._hash_token(token, salt)
        if hmac.compare_digest(stored_hash, candidate):
            rec["last_seen_at"] = datetime.now(timezone.utc).isoformat()
            return True
        return False

    def verify_signed_request(
        self,
        device_id: str,
        token: str,
        timestamp: str,
        nonce: str,
        body_bytes: bytes,
        signature: str,
    ) -> Tuple[bool, str]:
        """Verifies bearer token, timestamp freshness, replay nonce, and HMAC-SHA256 payload signature."""
        if not self.verify_bearer_token(device_id, token):
            return False, "Unauthorized or disconnected device token."

        try:
            ts_num = float(timestamp)
        except Exception:
            return False, "Invalid request timestamp."

        now = time.time()
        if abs(now - ts_num) > 300.0:
            return False, "Request timestamp outside allowed 5-minute window."

        if not nonce or len(nonce) < 8:
            return False, "Invalid or missing nonce."

        # Prune expired nonces and reject replays
        self._seen_nonces = {k: v for k, v in self._seen_nonces.items() if now - v <= 300.0}
        nonce_key = f"{device_id}:{nonce}"
        if nonce_key in self._seen_nonces:
            return False, "Replay detected (duplicate nonce)."

        expected = hmac.new(
            token.encode("utf-8"),
            f"{timestamp}.{nonce}.".encode("utf-8") + body_bytes,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, signature or ""):
            return False, "Invalid HMAC request signature."

        self._seen_nonces[nonce_key] = now
        return True, "OK"

    def list_devices(self) -> List[Dict[str, Any]]:
        safe_list: List[Dict[str, Any]] = []
        for rec in self._devices.values():
            safe_list.append({
                "device_id": rec["device_id"],
                "device_name": rec["device_name"],
                "platform": rec["platform"],
                "status": rec["status"],
                "ip_address": rec.get("ip_address", ""),
                "capabilities": json.loads(rec["capabilities"]) if isinstance(rec.get("capabilities"), str) else (rec.get("capabilities") or []),
                "created_at": rec["created_at"],
                "last_seen_at": rec.get("last_seen_at"),
            })
        return safe_list

    @staticmethod
    def ensure_local_tls_cert(cert_dir: Path | str, san_ips: Optional[List[str]] = None) -> Tuple[Path, Path]:
        """Generates a self-signed TLS certificate for encrypted local LAN HTTPS/WSS."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        cdir = Path(cert_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        cert_path = cdir / "bridge_cert.pem"
        key_path = cdir / "bridge_key.pem"
        if cert_path.exists() and key_path.exists():
            return cert_path, key_path

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "OfflineMind Local Bridge"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OfflineMind Local-First"),
        ])

        alt_names: List[x509.GeneralName] = [
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]
        for ip_str in (san_ips or []):
            try:
                alt_names.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
            except ValueError:
                pass

        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
            .sign(key, hashes.SHA256())
        )

        with open(key_path, "wb") as f:
            f.write(
                key.private_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PrivateFormat.TraditionalOpenSSL,
                    encryption_algorithm=serialization.NoEncryption(),
                )
            )
        with open(cert_path, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))

        return cert_path, key_path
