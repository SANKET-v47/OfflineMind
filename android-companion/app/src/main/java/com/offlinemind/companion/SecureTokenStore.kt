package com.offlinemind.companion

import android.content.Context
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * Keystore-backed encrypted storage for pairing token, device ID, and SAF folder URI.
 * Never stores secrets in plain text.
 */
class SecureTokenStore(context: Context) {
    private val masterKey = MasterKey.Builder(context)
        .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
        .build()

    private val prefs = EncryptedSharedPreferences.create(
        context,
        "offlinemind_secure_prefs",
        masterKey,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    var serverUrl: String
        get() = prefs.getString("server_url", "") ?: ""
        set(value) = prefs.edit().putString("server_url", value.trim().trimEnd('/')).apply()

    var deviceId: String
        get() = prefs.getString("device_id", "") ?: ""
        set(value) = prefs.edit().putString("device_id", value).apply()

    var bearerToken: String
        get() = prefs.getString("bearer_token", "") ?: ""
        set(value) = prefs.edit().putString("bearer_token", value).apply()

    var safTreeUri: String
        get() = prefs.getString("saf_tree_uri", "") ?: ""
        set(value) = prefs.edit().putString("saf_tree_uri", value).apply()

    fun isPaired(): Boolean = serverUrl.isNotEmpty() && deviceId.isNotEmpty() && bearerToken.isNotEmpty()

    fun clearSession() {
        prefs.edit()
            .remove("device_id")
            .remove("bearer_token")
            .apply()
    }
}
