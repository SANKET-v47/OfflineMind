package com.offlinemind.companion

/**
 * Local Android-side protection denylist enforcing zero access to banking, UPI,
 * wallets, password managers, and authenticator apps even if requested remotely.
 */
object ProtectedPackages {
    private val blockedKeywords = listOf(
        "bank", "banking", "netbanking", "upi", "paytm", "phonepe", "gpay",
        "paisa", "bhim", "paypal", "venmo", "razorpay", "stripe", "hdfc",
        "icici", "sbi", "yono", "axis", "kotak", "chase", "wallet",
        "bitwarden", "1password", "keepass", "lastpass", "dashlane", "nordpass",
        "authenticator", "authy", "keychain", "credential"
    )

    private val exactBlockedPackages = setOf(
        "com.google.android.apps.nbu.paisa.user",
        "com.phonepe.app",
        "net.one97.paytm",
        "in.org.npci.upiapp",
        "com.sbi.lotusintouch",
        "com.csam.icici.bank.imobile",
        "com.snapwork.hdfc",
        "com.axis.mobile",
        "com.x8bit.bitwarden",
        "com.onepassword.android",
        "com.google.android.apps.authenticator2",
        "com.azure.authenticator"
    )

    fun isProtected(packageOrApp: String): Boolean {
        val clean = packageOrApp.trim().lowercase()
        if (clean.isEmpty()) return true
        if (clean in exactBlockedPackages) return true
        return blockedKeywords.any { clean.contains(it) }
    }
}
