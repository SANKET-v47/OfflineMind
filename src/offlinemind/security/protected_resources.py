"""Central Protected Resources Manager enforcing strict exclusion of banking, auth secrets, and confidential data."""

from __future__ import annotations
import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from offlinemind.db.connection import DatabaseManager

logger = logging.getLogger(__name__)


class ProtectedCategory:
    BANKING_PAYMENTS = "banking_and_payments"
    AUTH_SECRETS = "authentication_and_secrets"
    CONFIDENTIAL = "confidential_information"
    OS_SECURITY = "os_security_critical"


# Built-in non-removable protection rules
BUILTIN_APP_RULES: List[Tuple[str, str, str]] = [
    # Banking & Payments (Desktop + Android package/app names)
    ("banking", ProtectedCategory.BANKING_PAYMENTS, "Banking applications"),
    ("netbanking", ProtectedCategory.BANKING_PAYMENTS, "NetBanking portals/apps"),
    ("gpay", ProtectedCategory.BANKING_PAYMENTS, "Google Pay"),
    ("google pay", ProtectedCategory.BANKING_PAYMENTS, "Google Pay"),
    ("com.google.android.apps.nbu.paisa.user", ProtectedCategory.BANKING_PAYMENTS, "Google Pay Android"),
    ("phonepe", ProtectedCategory.BANKING_PAYMENTS, "PhonePe UPI"),
    ("com.phonepe.app", ProtectedCategory.BANKING_PAYMENTS, "PhonePe Android"),
    ("paytm", ProtectedCategory.BANKING_PAYMENTS, "Paytm Wallet/UPI"),
    ("net.one97.paytm", ProtectedCategory.BANKING_PAYMENTS, "Paytm Android"),
    ("bhim", ProtectedCategory.BANKING_PAYMENTS, "BHIM UPI"),
    ("in.org.npci.upiapp", ProtectedCategory.BANKING_PAYMENTS, "BHIM Android"),
    ("paypal", ProtectedCategory.BANKING_PAYMENTS, "PayPal"),
    ("venmo", ProtectedCategory.BANKING_PAYMENTS, "Venmo"),
    ("razorpay", ProtectedCategory.BANKING_PAYMENTS, "Razorpay"),
    ("stripe", ProtectedCategory.BANKING_PAYMENTS, "Stripe"),
    ("hdfc", ProtectedCategory.BANKING_PAYMENTS, "HDFC Bank"),
    ("icici", ProtectedCategory.BANKING_PAYMENTS, "ICICI Bank"),
    ("sbi", ProtectedCategory.BANKING_PAYMENTS, "SBI / YONO Banking"),
    ("yono", ProtectedCategory.BANKING_PAYMENTS, "SBI YONO"),
    ("axis bank", ProtectedCategory.BANKING_PAYMENTS, "Axis Bank"),
    ("kotak", ProtectedCategory.BANKING_PAYMENTS, "Kotak Bank"),
    ("chase", ProtectedCategory.BANKING_PAYMENTS, "Chase Bank"),
    ("citibank", ProtectedCategory.BANKING_PAYMENTS, "Citibank"),
    ("wallet", ProtectedCategory.BANKING_PAYMENTS, "Digital payment wallet"),
    # Authentication & Password Managers
    ("bitwarden", ProtectedCategory.AUTH_SECRETS, "Bitwarden password manager"),
    ("com.x8bit.bitwarden", ProtectedCategory.AUTH_SECRETS, "Bitwarden Android"),
    ("1password", ProtectedCategory.AUTH_SECRETS, "1Password"),
    ("keepass", ProtectedCategory.AUTH_SECRETS, "KeePass password manager"),
    ("lastpass", ProtectedCategory.AUTH_SECRETS, "LastPass"),
    ("dashlane", ProtectedCategory.AUTH_SECRETS, "Dashlane"),
    ("nordpass", ProtectedCategory.AUTH_SECRETS, "NordPass"),
    ("authy", ProtectedCategory.AUTH_SECRETS, "Authy 2FA"),
    ("authenticator", ProtectedCategory.AUTH_SECRETS, "2FA / OTP Authenticator"),
    ("com.google.android.apps.authenticator2", ProtectedCategory.AUTH_SECRETS, "Google Authenticator"),
    ("com.azure.authenticator", ProtectedCategory.AUTH_SECRETS, "Microsoft Authenticator"),
    ("credential manager", ProtectedCategory.AUTH_SECRETS, "Windows Credential Manager"),
    ("keychain", ProtectedCategory.AUTH_SECRETS, "System keychain"),
]

BUILTIN_URL_PATTERNS: List[Tuple[str, str, str]] = [
    (r"(?i)\b(netbanking|onlinebanking|ebanking|ibanking)\b", ProtectedCategory.BANKING_PAYMENTS, "Online banking URL"),
    (r"(?i)\b(hdfcbank|icicibank|onlinesbi|sbi\.co\.in|axisbank|kotak|chase|bankofamerica|wellsfargo|citibank)\b", ProtectedCategory.BANKING_PAYMENTS, "Banking domain"),
    (r"(?i)\b(paypal|paytm|phonepe|razorpay|stripe\.com/pay|upi|checkout|payment)\b", ProtectedCategory.BANKING_PAYMENTS, "Payment/checkout URL"),
    (r"(?i)(chrome://settings/passwords|edge://settings/passwords|about:logins)", ProtectedCategory.AUTH_SECRETS, "Browser password manager"),
]

BUILTIN_PATH_PATTERNS: List[Tuple[str, str, str]] = [
    # Secrets & Credentials
    (r"(?i)(^|[\\/])\.env(\.|$)", ProtectedCategory.AUTH_SECRETS, "Environment secrets file"),
    (r"(?i)\.(pem|key|p12|pfx|kdbx|ovpn|jks|keystore)$", ProtectedCategory.AUTH_SECRETS, "Private key / keystore / password vault"),
    (r"(?i)(^|[\\/])(\.ssh|\.gnupg|\.aws|\.kube)([\\/]|$)", ProtectedCategory.AUTH_SECRETS, "SSH / GPG / Cloud credentials directory"),
    (r"(?i)(^|[\\/])(id_rsa|id_ed25519|id_ecdsa|id_dsa)(\.pub)?$", ProtectedCategory.AUTH_SECRETS, "SSH key pair"),
    (r"(?i)(^|[\\/])(login data|logins\.json|key4\.db|wand\.dat|web data|cookies\.sqlite)$", ProtectedCategory.AUTH_SECRETS, "Browser password/cookie database"),
    (r"(?i)(password|passcode|recovery[_-]?code|backup[_-]?code|api[_-]?key|secret[_-]?token|otp[_-]?backup)", ProtectedCategory.AUTH_SECRETS, "Password / token / recovery file"),
    # Banking & Financial docs
    (r"(?i)(bank[_-]?statement|credit[_-]?card|debit[_-]?card|upi[_-]?pin|card[_-]?details|tax[_-]?return|itr[_-]?\d*)", ProtectedCategory.BANKING_PAYMENTS, "Financial/banking document"),
    # Confidential & Identity docs
    (r"(?i)(confidential|private[_-]?vault|secret[_-]?docs|aadhaar|pan[_-]?card|passport|ssn|social[_-]?security|biometric)", ProtectedCategory.CONFIDENTIAL, "Confidential or identity document"),
    # OS security critical paths
    (r"(?i)^[a-z]:[\\/]windows[\\/](system32[\\/]config|ntds|repair)([\\/]|$)", ProtectedCategory.OS_SECURITY, "Windows SAM/SYSTEM security hive"),
]

BUILTIN_COMMAND_PATTERNS: List[Tuple[str, str, str]] = [
    (r"(?i)\b(cmdkey|mimikatz|sekurlsa|lsass|procdump|reg\s+save\s+hklm\\sam)\b", ProtectedCategory.AUTH_SECRETS, "Credential dumping command"),
    (r"(?i)\bnetsh\s+wlan\s+show\s+profile.*key\s*=\s*clear\b", ProtectedCategory.AUTH_SECRETS, "Wi-Fi password extraction"),
    (r"(?i)(\.ssh|id_rsa|id_ed25519|login data|key4\.db|\.kdbx|\.env)\b", ProtectedCategory.AUTH_SECRETS, "Indirect secret file command"),
    (r"(?i)\b(disable-mppreference|set-mppreference\s+-disablerealtimemonitoring|sc\s+stop\s+windefend)\b", ProtectedCategory.OS_SECURITY, "Security software tampering"),
]

# Output scrubbing patterns (so secrets never enter memory, RAG, logs, or model context)
SENSITIVE_TEXT_PATTERNS: List[Tuple[str, str]] = [
    (r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]"),
    (r"(?i)\b(otp|verification code|one-time password|passcode|pin)\s*(?:is|:|=)\s*\d{4,8}\b", "[REDACTED_OTP_OR_PIN]"),
    (r"\b(?:\d[ -]*?){13,19}\b", "[REDACTED_CARD_OR_ACCOUNT]"),
    (r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b", "[REDACTED_JWT_TOKEN]"),
    (r"(?i)\b(api[_-]?key|secret[_-]?key|access[_-]?token|password|passwd|cvv)\s*[:=]\s*['\"]?[^\s'\"]{4,}['\"]?", r"\1=[REDACTED]"),
    (r"\bsk-[A-Za-z0-9]{20,}\b", "[REDACTED_API_KEY]"),
]


class ProtectedResourcesManager:
    """Central non-bypassable guard protecting banking, auth secrets, and confidential resources."""

    def __init__(self, db: Optional[DatabaseManager] = None, permitted_roots: Optional[List[Path | str]] = None):
        self.db = db
        self.permitted_roots: List[Path] = [Path(r).resolve() for r in (permitted_roots or [])]
        self._custom_rules: List[Dict[str, Any]] = []
        if self.db is not None:
            self._load_rules_from_db()

    def _load_rules_from_db(self) -> None:
        assert self.db is not None
        rows = self.db.fetchall("SELECT * FROM protected_rules WHERE is_enabled = 1;")
        self._custom_rules = [dict(r) for r in rows]

    def set_permitted_roots(self, roots: List[Path | str]) -> None:
        self.permitted_roots = [Path(r).resolve() for r in roots]

    def add_rule(
        self,
        rule_type: str,  # 'folder', 'file_pattern', 'app', 'url', 'command'
        pattern: str,
        category: str = ProtectedCategory.CONFIDENTIAL,
        description: str = "",
    ) -> str:
        clean_type = rule_type.strip().lower()
        clean_pattern = pattern.strip()
        if clean_type not in {"folder", "file_pattern", "app", "url", "command"}:
            raise ValueError(f"Unsupported rule_type: {rule_type}")
        if not clean_pattern:
            raise ValueError("Protected rule pattern cannot be empty.")

        if clean_type == "folder":
            clean_pattern = str(Path(clean_pattern).resolve())

        rule_id = f"prot_{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc).isoformat()
        rule = {
            "rule_id": rule_id,
            "rule_type": clean_type,
            "pattern": clean_pattern,
            "category": category,
            "description": description or f"User-protected {clean_type}: {clean_pattern}",
            "is_builtin": 0,
            "is_enabled": 1,
            "created_at": now,
        }
        if self.db is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    """INSERT INTO protected_rules (
                        rule_id, rule_type, pattern, category, description, is_builtin, is_enabled, created_at
                    ) VALUES (?, ?, ?, ?, ?, 0, 1, ?);""",
                    (rule_id, clean_type, clean_pattern, category, rule["description"], now),
                )
        self._custom_rules.append(rule)
        return rule_id

    def remove_rule(self, rule_id: str) -> bool:
        """Removes a user-defined rule. Built-in security rules cannot be deleted."""
        for i, r in enumerate(self._custom_rules):
            if r["rule_id"] == rule_id:
                if r.get("is_builtin"):
                    return False
                self._custom_rules.pop(i)
                if self.db is not None:
                    with self.db.transaction() as conn:
                        conn.execute("DELETE FROM protected_rules WHERE rule_id = ? AND is_builtin = 0;", (rule_id,))
                return True
        return False

    def list_rules(self) -> List[Dict[str, Any]]:
        """Returns built-in protection summary plus all custom user rules."""
        builtin_summary = [
            {
                "rule_id": f"builtin_app_{i}",
                "rule_type": "app",
                "pattern": pat,
                "category": cat,
                "description": desc,
                "is_builtin": 1,
                "is_enabled": 1,
            }
            for i, (pat, cat, desc) in enumerate(BUILTIN_APP_RULES[:15])
        ]
        return list(self._custom_rules) + builtin_summary

    def is_path_protected(
        self,
        path: Path | str,
        enforce_permitted_roots: bool = False,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """Checks whether a filesystem path is protected or outside permitted roots (default-deny)."""
        try:
            raw = str(path).strip()
            if not raw:
                return True, ProtectedCategory.CONFIDENTIAL, "Empty or unclassifiable path denied by default."
            resolved = Path(raw).resolve()
            norm_str = str(resolved)
        except Exception as e:
            return True, ProtectedCategory.CONFIDENTIAL, f"Unresolvable path denied by default: {e}"

        # 1. Built-in path patterns
        for pat, cat, desc in BUILTIN_PATH_PATTERNS:
            if re.search(pat, norm_str):
                return True, cat, f"Blocked by built-in protection ({desc})"

        # 2. Custom folder & file_pattern rules
        for r in self._custom_rules:
            if not r.get("is_enabled", 1):
                continue
            rtype = r["rule_type"]
            rpat = r["pattern"]
            if rtype == "folder":
                try:
                    prot_dir = Path(rpat).resolve()
                    if resolved == prot_dir or prot_dir in resolved.parents:
                        return True, r["category"], f"Inside protected folder ({r['description']})"
                except Exception:
                    return True, ProtectedCategory.CONFIDENTIAL, "Protected folder comparison failed; denied by default."
            elif rtype == "file_pattern":
                if re.search(rpat, norm_str, re.IGNORECASE):
                    return True, r["category"], f"Matched protected pattern ({r['description']})"

        # 3. Default-deny outside explicitly permitted roots if enforced
        if enforce_permitted_roots:
            if not self.permitted_roots:
                return True, ProtectedCategory.CONFIDENTIAL, "No permitted folder roots configured; default-deny."
            inside_allowed = any(
                resolved == root or root in resolved.parents
                for root in self.permitted_roots
            )
            if not inside_allowed:
                return True, ProtectedCategory.CONFIDENTIAL, f"Path '{resolved.name}' is outside permitted folders (default-deny)."

        return False, None, None

    def is_app_protected(
        self,
        app_or_package: str,
        window_title: str = "",
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """Checks app name, Android package ID, or active window title against protected denylist."""
        combined = f"{app_or_package or ''} {window_title or ''}".strip().lower()
        if not combined:
            return False, None, None

        for pat, cat, desc in BUILTIN_APP_RULES:
            if pat in combined:
                return True, cat, f"Protected application detected ({desc})"

        for r in self._custom_rules:
            if r.get("is_enabled", 1) and r["rule_type"] == "app":
                if r["pattern"].lower() in combined:
                    return True, r["category"], f"User-protected app ({r['description']})"

        return False, None, None

    def is_url_protected(self, url: str) -> Tuple[bool, Optional[str], Optional[str]]:
        clean = (url or "").strip()
        if not clean:
            return True, ProtectedCategory.CONFIDENTIAL, "Empty URL denied by default."

        for pat, cat, desc in BUILTIN_URL_PATTERNS:
            if re.search(pat, clean):
                return True, cat, f"Protected website/URL ({desc})"

        for r in self._custom_rules:
            if r.get("is_enabled", 1) and r["rule_type"] == "url":
                if r["pattern"].lower() in clean.lower():
                    return True, r["category"], f"User-protected URL ({r['description']})"

        return False, None, None

    def is_command_protected(self, command: str) -> Tuple[bool, Optional[str], Optional[str]]:
        """Detects attempts to access protected resources indirectly via shell/terminal commands."""
        clean = (command or "").strip()
        if not clean:
            return True, ProtectedCategory.OS_SECURITY, "Empty command denied by default."

        for pat, cat, desc in BUILTIN_COMMAND_PATTERNS:
            if re.search(pat, clean):
                return True, cat, f"Protected command blocked ({desc})"

        # Check if command embeds any protected path token or custom rule
        for pat, cat, desc in BUILTIN_PATH_PATTERNS:
            for token in re.split(r"[\s\"']+", clean):
                if token and re.search(pat, token):
                    return True, cat, f"Command references protected resource ({desc})"

        for r in self._custom_rules:
            if r.get("is_enabled", 1) and r["rule_type"] in {"folder", "command", "app"}:
                if r["pattern"].lower() in clean.lower():
                    return True, r["category"], f"Command references protected rule ({r['description']})"

        return False, None, None

    def is_text_sensitive(self, text: str) -> Tuple[bool, Optional[str]]:
        if not text:
            return False, None
        for pat, label in SENSITIVE_TEXT_PATTERNS:
            if re.search(pat, text):
                return True, label
        return False, None

    def redact_sensitive_text(self, text: str) -> str:
        """Masks secrets, OTPs, card numbers, and private keys before logging, memory, or LLM context."""
        if not text:
            return ""
        redacted = text
        for pat, replacement in SENSITIVE_TEXT_PATTERNS:
            redacted = re.sub(pat, replacement, redacted)
        return redacted
