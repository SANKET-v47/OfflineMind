"""Device Control & Security Dashboard UI for OfflineMind (Windows + Android + Permissions + Protected Resources)."""

from __future__ import annotations
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Optional

from offlinemind.bridge.server import AndroidBridgeServer, get_local_lan_ip
from offlinemind.control.device_auth import DeviceAuthenticationManager
from offlinemind.control.emergency import DeviceDisconnectManager
from offlinemind.security.permissions import IMMUTABLE_BLOCKED_ACTIONS, PermissionLevel
from offlinemind.tools.manager import ToolManager


class DeviceControlDashboard(tk.Toplevel):
    """Unified Security & Cross-Device Control Center."""

    def __init__(
        self,
        parent: tk.Misc,
        tool_mgr: ToolManager,
        auth_mgr: DeviceAuthenticationManager,
        disconnect_mgr: DeviceDisconnectManager,
        bridge_server: Optional[AndroidBridgeServer] = None,
    ):
        super().__init__(parent)
        self.title("🛡️ OfflineMind — Device Control & Security Dashboard")
        self.geometry("920x640")
        self.configure(bg="#181825")

        self.tool_mgr = tool_mgr
        self.auth_mgr = auth_mgr
        self.disconnect_mgr = disconnect_mgr
        self.bridge_server = bridge_server

        self._build_ui()
        self._refresh_all()

    def _build_ui(self) -> None:
        # 1. Top Status & Emergency Controls Banner
        top = tk.Frame(self, bg="#1e1e2e", padx=14, pady=10)
        top.pack(fill="x", padx=12, pady=(10, 6))

        left = tk.Frame(top, bg="#1e1e2e")
        left.pack(side="left", fill="x", expand=True)
        self.lbl_win_status = tk.Label(left, text="💻 Windows: ACTIVE", bg="#1e1e2e", fg="#a6e3a1", font=("Segoe UI", 10, "bold"))
        self.lbl_win_status.pack(anchor="w")
        self.lbl_android_status = tk.Label(left, text="📱 Android: Not Connected", bg="#1e1e2e", fg="#fab387", font=("Segoe UI", 10, "bold"))
        self.lbl_android_status.pack(anchor="w")
        self.lbl_bridge_status = tk.Label(left, text="🔗 LAN Bridge: Stopped", bg="#1e1e2e", fg="#a6adc8", font=("Segoe UI", 9))
        self.lbl_bridge_status.pack(anchor="w")

        ctrl_box = tk.Frame(top, bg="#1e1e2e")
        ctrl_box.pack(side="right")

        self.btn_pause = tk.Button(
            ctrl_box, text="⏸ Pause Assistant", bg="#f9e2af", fg="#11111b",
            font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=6, command=self._toggle_pause
        )
        self.btn_pause.pack(side="left", padx=4)

        tk.Button(
            ctrl_box, text="🔌 Disconnect Android", bg="#fab387", fg="#11111b",
            font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=6, command=self._disconnect_all_android
        ).pack(side="left", padx=4)

        self.btn_emergency = tk.Button(
            ctrl_box, text="🛑 EMERGENCY STOP", bg="#f38ba8", fg="#11111b",
            font=("Segoe UI", 9, "bold"), relief="flat", padx=12, pady=6, command=self._toggle_emergency_stop
        )
        self.btn_emergency.pack(side="left", padx=4)

        # 2. Tabbed Views
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=6)

        self._build_devices_tab()
        self._build_permissions_tab()
        self._build_protected_tab()
        self._build_approvals_tab()
        self._build_audit_tab()

        # 3. Bottom Refresh Bar
        bottom = tk.Frame(self, bg="#181825")
        bottom.pack(fill="x", padx=12, pady=(0, 10))
        tk.Button(
            bottom, text="🔄 Refresh Dashboard", bg="#313244", fg="#cdd6f4",
            font=("Segoe UI", 9), relief="flat", padx=12, pady=4, command=self._refresh_all
        ).pack(side="right")

    def _build_devices_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="Devices & Pairing")

        cols = ("Device ID", "Name", "Platform", "Status", "IP", "Last Seen")
        self.dev_tree = ttk.Treeview(tab, columns=cols, show="headings")
        for c in cols:
            self.dev_tree.heading(c, text=c)
            self.dev_tree.column(c, width=130)
        self.dev_tree.pack(fill="both", expand=True)

        btns = tk.Frame(tab)
        btns.pack(fill="x", pady=8)
        tk.Button(btns, text="🚀 Start/Stop LAN Bridge", bg="#89b4fa", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._toggle_bridge).pack(side="left", padx=4)
        tk.Button(btns, text="🔑 Generate Pairing PIN", bg="#a6e3a1", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._generate_pin).pack(side="left", padx=4)
        tk.Button(btns, text="✅ Approve Selected Device", bg="#94e2d5", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._approve_device).pack(side="left", padx=4)
        tk.Button(btns, text="⛔ Revoke Selected", bg="#f38ba8", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._revoke_device).pack(side="left", padx=4)

    def _build_permissions_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="Permissions")

        cols = ("Action Key", "Level", "Category", "Description")
        self.perm_tree = ttk.Treeview(tab, columns=cols, show="headings")
        self.perm_tree.heading("Action Key", text="Action Key")
        self.perm_tree.heading("Level", text="Level")
        self.perm_tree.heading("Category", text="Category")
        self.perm_tree.heading("Description", text="Description")
        self.perm_tree.column("Action Key", width=160)
        self.perm_tree.column("Level", width=150)
        self.perm_tree.column("Category", width=120)
        self.perm_tree.column("Description", width=400)
        self.perm_tree.pack(fill="both", expand=True)

        btns = tk.Frame(tab)
        btns.pack(fill="x", pady=8)
        tk.Button(btns, text="Set AUTO (Level 1)", bg="#a6e3a1", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=lambda: self._set_perm(PermissionLevel.AUTO)).pack(side="left", padx=4)
        tk.Button(btns, text="Set ASK (Level 2)", bg="#f9e2af", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=lambda: self._set_perm(PermissionLevel.ASK_BEFORE_ACTION)).pack(side="left", padx=4)
        tk.Button(btns, text="🚫 Revoke / BLOCK (Level 3)", bg="#f38ba8", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=lambda: self._set_perm(PermissionLevel.BLOCKED)).pack(side="left", padx=4)

    def _build_protected_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="Protected Resources")

        cols = ("Rule ID", "Type", "Pattern", "Category", "Built-In")
        self.prot_tree = ttk.Treeview(tab, columns=cols, show="headings")
        for c in cols:
            self.prot_tree.heading(c, text=c)
        self.prot_tree.column("Rule ID", width=120)
        self.prot_tree.column("Type", width=90)
        self.prot_tree.column("Pattern", width=260)
        self.prot_tree.column("Category", width=180)
        self.prot_tree.column("Built-In", width=70)
        self.prot_tree.pack(fill="both", expand=True)

        btns = tk.Frame(tab)
        btns.pack(fill="x", pady=8)
        tk.Button(btns, text="📁 Protect Folder...", bg="#cba6f7", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._add_protected_folder).pack(side="left", padx=4)
        tk.Button(btns, text="➕ Protect App / URL / Pattern", bg="#89b4fa", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._add_protected_pattern).pack(side="left", padx=4)
        tk.Button(btns, text="🗑️ Remove Custom Rule", bg="#f38ba8", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._remove_protected_rule).pack(side="left", padx=4)

    def _build_approvals_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="Pending Approvals")

        cols = ("Request ID", "Device", "Tool", "Summary", "Arguments")
        self.apr_tree = ttk.Treeview(tab, columns=cols, show="headings")
        for c in cols:
            self.apr_tree.heading(c, text=c)
        self.apr_tree.column("Request ID", width=120)
        self.apr_tree.column("Device", width=90)
        self.apr_tree.column("Tool", width=140)
        self.apr_tree.column("Summary", width=260)
        self.apr_tree.column("Arguments", width=220)
        self.apr_tree.pack(fill="both", expand=True)

        btns = tk.Frame(tab)
        btns.pack(fill="x", pady=8)
        tk.Button(btns, text="✅ Approve & Execute", bg="#a6e3a1", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._approve_request).pack(side="left", padx=4)
        tk.Button(btns, text="❌ Deny Request", bg="#f38ba8", fg="#11111b", font=("Segoe UI", 9, "bold"), relief="flat", padx=10, pady=4, command=self._deny_request).pack(side="left", padx=4)

    def _build_audit_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text="Recent & Blocked Actions")

        cols = ("Time", "Device", "Tool", "Level", "Outcome", "Rule", "Summary")
        self.audit_tree = ttk.Treeview(tab, columns=cols, show="headings")
        for c in cols:
            self.audit_tree.heading(c, text=c)
        self.audit_tree.column("Time", width=130)
        self.audit_tree.column("Device", width=70)
        self.audit_tree.column("Tool", width=130)
        self.audit_tree.column("Level", width=120)
        self.audit_tree.column("Outcome", width=100)
        self.audit_tree.column("Rule", width=110)
        self.audit_tree.column("Summary", width=220)
        self.audit_tree.pack(fill="both", expand=True)

    def _refresh_all(self) -> None:
        # Status header
        if self.tool_mgr.emergency_ctrl.is_stopped:
            self.lbl_win_status.config(text="🛑 EMERGENCY STOP ACTIVE — All Device Actions Halted", fg="#f38ba8")
            self.btn_emergency.config(text="🔄 Reset Emergency Stop", bg="#a6e3a1")
        elif self.tool_mgr.emergency_ctrl.is_paused:
            self.lbl_win_status.config(text="⏸ Windows: PAUSED by User", fg="#f9e2af")
            self.btn_pause.config(text="▶ Resume Assistant", bg="#a6e3a1")
            self.btn_emergency.config(text="🛑 EMERGENCY STOP", bg="#f38ba8")
        else:
            self.lbl_win_status.config(text="💻 Windows: ACTIVE (Protected Gate Enforced)", fg="#a6e3a1")
            self.btn_pause.config(text="⏸ Pause Assistant", bg="#f9e2af")
            self.btn_emergency.config(text="🛑 EMERGENCY STOP", bg="#f38ba8")

        connected = self.disconnect_mgr.list_connected()
        if connected:
            names = ", ".join(f"{c['device_name']} ({c['device_id'][:8]})" for c in connected)
            self.lbl_android_status.config(text=f"📱 Android: CONNECTED — {names}", fg="#a6e3a1")
        else:
            self.lbl_android_status.config(text="📱 Android: Not Connected", fg="#fab387")

        if self.bridge_server and self.bridge_server.is_running:
            scheme = "https" if self.bridge_server.use_tls else "http"
            self.lbl_bridge_status.config(text=f"🔗 LAN Bridge: Running at {scheme}://{get_local_lan_ip()}:{self.bridge_server.port}", fg="#89b4fa")
        else:
            self.lbl_bridge_status.config(text="🔗 LAN Bridge: Stopped (Local-Only)", fg="#a6adc8")

        # Populate Devices
        for i in self.dev_tree.get_children():
            self.dev_tree.delete(i)
        for d in self.auth_mgr.list_devices():
            self.dev_tree.insert("", "end", values=(
                d["device_id"], d["device_name"], d["platform"], d["status"], d.get("ip_address", ""), (d.get("last_seen_at") or "")[:19]
            ))

        # Populate Permissions
        for i in self.perm_tree.get_children():
            self.perm_tree.delete(i)
        for p in self.tool_mgr.permission_mgr.list_policies():
            self.perm_tree.insert("", "end", values=(p["action_key"], p["permission_level"], p["category"], p["description"]))

        # Populate Protected Rules
        for i in self.prot_tree.get_children():
            self.prot_tree.delete(i)
        for r in self.tool_mgr.protector.list_rules():
            self.prot_tree.insert("", "end", values=(
                r["rule_id"], r["rule_type"], r["pattern"], r["category"], "Yes" if r.get("is_builtin") else "Custom"
            ))

        # Populate Pending Approvals
        for i in self.apr_tree.get_children():
            self.apr_tree.delete(i)
        for a in self.tool_mgr.approval_mgr.list_pending():
            self.apr_tree.insert("", "end", values=(
                a["request_id"], a.get("device_id", ""), a["tool_name"], a["action_summary"], a.get("arguments_redacted", "")
            ))

        # Populate Audit Logs
        for i in self.audit_tree.get_children():
            self.audit_tree.delete(i)
        for log in self.tool_mgr.audit_logger.get_recent_logs(limit=60):
            self.audit_tree.insert("", "end", values=(
                log["timestamp"][:19], log["device_target"], log["tool_name"],
                log["permission_level"], log["outcome"], log.get("rule_matched") or "", log.get("summary", "")
            ))

    def _toggle_pause(self) -> None:
        if self.tool_mgr.emergency_ctrl.is_stopped:
            messagebox.showwarning("Emergency Stop Active", "Reset Emergency Stop before resuming.", parent=self)
            return
        if self.tool_mgr.emergency_ctrl.is_paused:
            self.tool_mgr.emergency_ctrl.resume()
        else:
            self.tool_mgr.emergency_ctrl.pause()
        self._refresh_all()

    def _toggle_emergency_stop(self) -> None:
        if self.tool_mgr.emergency_ctrl.is_stopped:
            if messagebox.askyesno("Reset Emergency Stop", "Re-enable device automation?", parent=self):
                self.tool_mgr.emergency_ctrl.reset_emergency_stop()
        else:
            self.tool_mgr.emergency_ctrl.trigger_emergency_stop("Dashboard Emergency Stop clicked")
        self._refresh_all()

    def _disconnect_all_android(self) -> None:
        self.disconnect_mgr.disconnect_all()
        for d in self.auth_mgr.list_devices():
            if d["status"] == "APPROVED":
                self.auth_mgr.disconnect_device(d["device_id"])
        self._refresh_all()
        messagebox.showinfo("Disconnected", "All paired Android devices disconnected and tokens cleared.", parent=self)

    def _toggle_bridge(self) -> None:
        if not self.bridge_server:
            messagebox.showinfo("Unavailable", "Bridge server is not configured.", parent=self)
            return
        if self.bridge_server.is_running:
            self.bridge_server.stop()
        else:
            self.bridge_server.start()
        self._refresh_all()

    def _generate_pin(self) -> None:
        pin_info = self.auth_mgr.generate_pairing_code()
        scheme = "https" if (self.bridge_server and self.bridge_server.use_tls) else "http"
        port = self.bridge_server.port if self.bridge_server else 8770
        messagebox.showinfo(
            "Android Pairing PIN",
            f"Pairing PIN: {pin_info['pairing_code']}\n"
            f"LAN URL: {scheme}://{get_local_lan_ip()}:{port}\n\n"
            "Enter these in the OfflineMind Android Companion app, then approve the device here.",
            parent=self,
        )

    def _approve_device(self) -> None:
        sel = self.dev_tree.selection()
        if not sel:
            return
        dev_id = str(self.dev_tree.item(sel[0])["values"][0])
        token = self.auth_mgr.approve_device(dev_id)
        if not token:
            messagebox.showerror("Error", "Could not approve device (may be revoked).", parent=self)
            return
        self._refresh_all()
        messagebox.showinfo(
            "Device Approved",
            f"Device '{dev_id}' approved!\n\nOne-Time Auth Token (copy to Android Companion):\n{token}\n\n"
            "Only a salted cryptographic hash is stored on disk.",
            parent=self,
        )

    def _revoke_device(self) -> None:
        sel = self.dev_tree.selection()
        if not sel:
            return
        dev_id = str(self.dev_tree.item(sel[0])["values"][0])
        self.disconnect_mgr.disconnect_device(dev_id)
        self.auth_mgr.revoke_device(dev_id)
        self._refresh_all()

    def _set_perm(self, level: PermissionLevel) -> None:
        sel = self.perm_tree.selection()
        if not sel:
            return
        key = str(self.perm_tree.item(sel[0])["values"][0])
        if key in IMMUTABLE_BLOCKED_ACTIONS and level != PermissionLevel.BLOCKED:
            messagebox.showwarning("Immutable Security Policy", f"'{key}' is permanently BLOCKED and cannot be enabled.", parent=self)
            return
        self.tool_mgr.permission_mgr.set_level(key, level)
        self._refresh_all()

    def _add_protected_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Select Folder to Mark Confidential / Protected")
        if folder:
            self.tool_mgr.protector.add_rule("folder", folder, description=f"Confidential folder: {folder}")
            self._refresh_all()

    def _add_protected_pattern(self) -> None:
        rtype = simpledialog.askstring("Rule Type", "Enter rule type (app, url, file_pattern, command):", parent=self)
        if not rtype or rtype.strip().lower() not in {"app", "url", "file_pattern", "command"}:
            return
        pat = simpledialog.askstring("Protected Pattern", f"Enter {rtype.strip()} pattern to block:", parent=self)
        if pat and pat.strip():
            self.tool_mgr.protector.add_rule(rtype.strip().lower(), pat.strip())
            self._refresh_all()

    def _remove_protected_rule(self) -> None:
        sel = self.prot_tree.selection()
        if not sel:
            return
        rid = str(self.prot_tree.item(sel[0])["values"][0])
        if not self.tool_mgr.protector.remove_rule(rid):
            messagebox.showwarning("Locked Rule", "Built-in security protections cannot be removed.", parent=self)
        self._refresh_all()

    def _approve_request(self) -> None:
        sel = self.apr_tree.selection()
        if not sel:
            return
        req_id = str(self.apr_tree.item(sel[0])["values"][0])
        res = self.tool_mgr.execute_approved_request(req_id)
        self._refresh_all()
        if res.success:
            messagebox.showinfo("Approved & Executed", f"Result:\n{res.output}", parent=self)
        else:
            messagebox.showwarning("Execution Notice", f"{res.error}", parent=self)

    def _deny_request(self) -> None:
        sel = self.apr_tree.selection()
        if not sel:
            return
        req_id = str(self.apr_tree.item(sel[0])["values"][0])
        self.tool_mgr.approval_mgr.deny(req_id)
        self.tool_mgr.audit_logger.log_event("windows", "approval", "deny_request", "ASK_BEFORE_ACTION", "DENIED", summary=f"User denied {req_id}")
        self._refresh_all()
