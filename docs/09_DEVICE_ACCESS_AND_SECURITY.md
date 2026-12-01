# OfflineMind — Secure Device Access & Android Companion Architecture

## Overview

OfflineMind extends its local-first AI core with controlled **Windows Desktop** and **Android Companion** automation governed by a strict **Zero-Bypass Security Layer**.

## Security Controllers

1. **`ProtectedResourcesManager`** (`src/offlinemind/security/protected_resources.py`)
   - Blocks banking/UPI apps, payment websites, password managers, browser password stores, SSH/GPG/API keys, OTPs, and user-marked confidential folders before tool execution.
   - Default-denies unresolvable paths or paths outside permitted roots on file-browse/organize tools.
   - Scrubs OTPs, card numbers, private keys, and JWTs before entering memory, RAG, audit logs, or LLM context.
2. **`PermissionManager`** (`src/offlinemind/security/permissions.py`)
   - **Level 1 (`AUTO`)**: Ordinary app launch/switch, permitted file browse/search/organize, system telemetry, reminders, safe settings/websites, Android status/notifications.
   - **Level 2 (`ASK_BEFORE_ACTION`)**: File deletion/overwrite, app termination, terminal commands, folder monitoring, Android mic STT & Accessibility actions.
   - **Level 3 (`BLOCKED`)**: Banking/payments, passwords/OTPs/keys, confidential files, security bypasses (immutable; cannot be enabled even with `user_confirmed=True`).
3. **`UserApprovalManager`** (`src/offlinemind/control/approvals.py`) — Persistent Level 2 approval queue.
4. **`DeviceAuthenticationManager`** (`src/offlinemind/control/device_auth.py`) — 6-digit pairing PIN, desktop user approval, PBKDF2-salted token hashes, HMAC-SHA256 replay-protected request signing, and local self-signed TLS generation.
5. **`ActivityAuditLogger`** (`src/offlinemind/control/audit_logger.py`) — SQLite `device_audit_logs` with secret redaction.
6. **`EmergencyStopController` & `DeviceDisconnectManager`** (`src/offlinemind/control/emergency.py`) — Instant global kill switch, pause/resume, and Android disconnect.

## Local LAN FastAPI Bridge & Android Companion

- **Bridge Server**: `src/offlinemind/bridge/server.py` (bound to loopback/local LAN only, never exposed publicly; rejects non-RFC1918 clients).
- **Android Companion**: Kotlin + Jetpack Compose project under `android-companion/` using Keystore `EncryptedSharedPreferences`, SAF folder permissions, Share Sheet receiver, TTS/STT, and an opt-in `OfflineMindAccessibilityService` that automatically suspends on banking/payment/password windows.
- **Desktop Dashboard**: `🛡️ Devices & Security` button in `run_gui.py` (`src/offlinemind/ui/device_dashboard.py`).
