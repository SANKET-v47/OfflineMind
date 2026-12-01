package com.offlinemind.companion

import android.accessibilityservice.AccessibilityService
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

/**
 * Opt-in AccessibilityService for approved Android automation.
 * Strictly suspends whenever a banking, payment, password manager, or password-field window is active.
 */
class OfflineMindAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: OfflineMindAccessibilityService? = null

        @Volatile
        var lastForegroundPackage: String = ""
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onDestroy() {
        instance = null
        super.onDestroy()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val pkg = event?.packageName?.toString() ?: return
        lastForegroundPackage = if (ProtectedPackages.isProtected(pkg)) "[PROTECTED_APP]" else pkg
    }

    override fun onInterrupt() {}

    fun performApprovedAction(actionType: String, targetText: String): Pair<Boolean, String> {
        val root = rootInActiveWindow ?: return false to "No active window"
        val currentPkg = root.packageName?.toString() ?: ""
        if (ProtectedPackages.isProtected(currentPkg)) {
            return false to "Suspended: Protected banking/authentication screen is active."
        }
        if (containsPasswordField(root)) {
            return false to "Suspended: Password/PIN input field detected on screen."
        }

        return when (actionType.lowercase()) {
            "back" -> performGlobalAction(GLOBAL_ACTION_BACK) to "Navigated back"
            "home" -> performGlobalAction(GLOBAL_ACTION_HOME) to "Navigated home"
            "click_text" -> {
                val nodes = root.findAccessibilityNodeInfosByText(targetText)
                val clickable = nodes?.firstOrNull { it.isClickable } ?: nodes?.firstOrNull()?.parent
                if (clickable != null && clickable.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                    true to "Clicked '$targetText'"
                } else {
                    false to "Could not find clickable element '$targetText'"
                }
            }
            else -> false to "Unsupported accessibility action: $actionType"
        }
    }

    private fun containsPasswordField(node: AccessibilityNodeInfo?): Boolean {
        if (node == null) return false
        if (node.isPassword) return true
        for (i in 0 until node.childCount) {
            if (containsPasswordField(node.getChild(i))) return true
        }
        return false
    }
}
