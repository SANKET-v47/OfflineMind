package com.offlinemind.companion

import android.os.Build
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.UUID
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Signed LAN HTTP client communicating with the OfflineMind FastAPI bridge.
 */
class BridgeClient(private val store: SecureTokenStore) {
    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    private val client: OkHttpClient by lazy {
        // Local LAN bridge uses self-signed TLS paired over trusted Wi-Fi; pin cert in production.
        val trustAll = arrayOf<TrustManager>(object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
            override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
            override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
        })
        val ssl = SSLContext.getInstance("TLS")
        ssl.init(null, trustAll, SecureRandom())
        OkHttpClient.Builder()
            .sslSocketFactory(ssl.socketFactory, trustAll[0] as X509TrustManager)
            .hostnameVerifier { _, _ -> true }
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(10, TimeUnit.SECONDS)
            .build()
    }

    private fun signPayload(token: String, timestamp: String, nonce: String, bodyBytes: ByteArray): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(token.toByteArray(Charsets.UTF_8), "HmacSHA256"))
        mac.update("$timestamp.$nonce.".toByteArray(Charsets.UTF_8))
        mac.update(bodyBytes)
        return mac.doFinal().joinToString("") { "%02x".format(it) }
    }

    private fun signedRequest(path: String, method: String, bodyJson: JSONObject? = null): Request {
        val bodyStr = bodyJson?.toString() ?: ""
        val bodyBytes = bodyStr.toByteArray(Charsets.UTF_8)
        val ts = (System.currentTimeMillis() / 1000.0).toString()
        val nonce = UUID.randomUUID().toString().replace("-", "")
        val sig = signPayload(store.bearerToken, ts, nonce, bodyBytes)

        val builder = Request.Builder()
            .url("${store.serverUrl}$path")
            .header("X-Device-Id", store.deviceId)
            .header("Authorization", "Bearer ${store.bearerToken}")
            .header("X-Timestamp", ts)
            .header("X-Nonce", nonce)
            .header("X-Signature", sig)

        if (method == "POST") {
            builder.post(bodyBytes.toRequestBody(jsonMedia))
        } else {
            builder.get()
        }
        return builder.build()
    }

    fun requestPairing(serverUrl: String, pairingCode: String): Pair<Boolean, String> {
        store.serverUrl = serverUrl
        val payload = JSONObject().apply {
            put("device_name", "${Build.MANUFACTURER} ${Build.MODEL}")
            put("platform", "android")
            put("pairing_code", pairingCode.trim())
            put("capabilities", JSONArray(listOf("apps", "settings", "status", "files_saf", "notes", "notifications", "tts_stt", "share")))
        }
        val req = Request.Builder()
            .url("${store.serverUrl}/api/v1/pair/request")
            .post(payload.toString().toRequestBody(jsonMedia))
            .build()
        client.newCall(req).execute().use { resp ->
            val txt = resp.body?.string() ?: "{}"
            val obj = JSONObject(txt)
            return if (resp.isSuccessful) {
                val devId = obj.getString("device_id")
                store.deviceId = devId
                true to devId
            } else {
                false to obj.optString("detail", "Pairing failed")
            }
        }
    }

    fun sendHeartbeat(status: JSONObject): Boolean {
        if (!store.isPaired()) return false
        client.newCall(signedRequest("/api/v1/device/heartbeat", "POST", status)).execute().use {
            return it.isSuccessful
        }
    }

    fun fetchNextCommand(): JSONObject? {
        if (!store.isPaired()) return null
        client.newCall(signedRequest("/api/v1/device/commands/next", "GET")).execute().use { resp ->
            if (!resp.isSuccessful) return null
            val obj = JSONObject(resp.body?.string() ?: "{}")
            return obj.optJSONObject("command")
        }
    }

    fun reportResult(commandId: String, success: Boolean, output: Any?, error: String? = null) {
        if (!store.isPaired()) return
        val payload = JSONObject().apply {
            put("command_id", commandId)
            put("success", success)
            put("output", output)
            put("error", error)
        }
        client.newCall(signedRequest("/api/v1/device/commands/result", "POST", payload)).execute().close()
    }

    fun shareContent(title: String, content: String, sourceApp: String? = null): Boolean {
        if (!store.isPaired()) return false
        val payload = JSONObject().apply {
            put("title", title)
            put("content", content)
            put("source_app", sourceApp)
            put("save_to_memory", true)
        }
        client.newCall(signedRequest("/api/v1/device/share", "POST", payload)).execute().use {
            return it.isSuccessful
        }
    }

    fun disconnect() {
        if (store.isPaired()) {
            try {
                client.newCall(signedRequest("/api/v1/device/disconnect", "POST", JSONObject())).execute().close()
            } catch (_: Exception) {
            }
        }
        store.clearSession()
    }
}
