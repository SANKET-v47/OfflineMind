package com.offlinemind.companion

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Environment
import android.os.StatFs
import android.provider.DocumentsContract
import android.provider.Settings
import android.speech.tts.TextToSpeech
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/**
 * Executes permitted Android actions via standard OS APIs without root or permission bypass.
 */
class DeviceController(
    private val context: Context,
    private val store: SecureTokenStore
) {
    private var tts: TextToSpeech? = null
    private val notesPrefs = context.getSharedPreferences("offlinemind_notes", Context.MODE_PRIVATE)

    init {
        tts = TextToSpeech(context) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.getDefault()
            }
        }
    }

    fun collectStatus(): JSONObject {
        val batteryIntent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = batteryIntent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = batteryIntent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val plugged = batteryIntent?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0
        val batteryPct = if (level >= 0 && scale > 0) (level * 100f) / scale else -1f

        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val caps = cm.getNetworkCapabilities(cm.activeNetwork)
        val netType = when {
            caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true -> "Wi-Fi"
            caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true -> "Cellular"
            else -> "Offline"
        }

        val stat = StatFs(Environment.getDataDirectory().path)
        val freeMb = (stat.availableBytes / (1024 * 1024)).toInt()

        return JSONObject().apply {
            put("battery_percent", batteryPct)
            put("is_charging", plugged > 0)
            put("network_type", netType)
            put("storage_free_mb", freeMb)
            put("foreground_package", OfflineMindAccessibilityService.lastForegroundPackage)
            put("accessibility_enabled", OfflineMindAccessibilityService.instance != null)
        }
    }

    fun executeCommand(action: String, params: JSONObject): Pair<Boolean, Any?> {
        return when (action) {
            "get_status" -> true to collectStatus()
            "launch_app" -> launchApp(params.optString("app"))
            "open_settings" -> openSettings(params.optString("screen"))
            "show_notification" -> showNotification(params.optString("title"), params.optString("message"))
            "create_note" -> createNote(params.optString("title"), params.optString("body"))
            "search_files" -> searchSafFiles(params.optString("query"))
            "speak_tts" -> speakText(params.optString("text"))
            "accessibility_action" -> executeAccessibility(params)
            else -> false to "Unsupported Android action: $action"
        }
    }

    private fun launchApp(appOrPkg: String): Pair<Boolean, String> {
        if (ProtectedPackages.isProtected(appOrPkg)) {
            return false to "Blocked: Protected banking, payment, or authentication app."
        }
        val pm = context.packageManager
        val directIntent = pm.getLaunchIntentForPackage(appOrPkg)
        if (directIntent != null) {
            directIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(directIntent)
            return true to "Launched package $appOrPkg"
        }
        val packages = pm.getInstalledApplications(0)
        val match = packages.firstOrNull {
            val label = pm.getApplicationLabel(it).toString()
            !ProtectedPackages.isProtected(it.packageName) &&
                !ProtectedPackages.isProtected(label) &&
                label.contains(appOrPkg, ignoreCase = true)
        } ?: return false to "Installed non-protected app '$appOrPkg' not found."

        val intent = pm.getLaunchIntentForPackage(match.packageName)
            ?: return false to "App is not launchable."
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
        return true to "Launched ${pm.getApplicationLabel(match)}"
    }

    private fun openSettings(screen: String): Pair<Boolean, String> {
        val action = when (screen.lowercase()) {
            "wifi" -> Settings.ACTION_WIFI_SETTINGS
            "bluetooth" -> Settings.ACTION_BLUETOOTH_SETTINGS
            "display" -> Settings.ACTION_DISPLAY_SETTINGS
            "sound" -> Settings.ACTION_SOUND_SETTINGS
            "battery" -> Settings.ACTION_BATTERY_SAVER_SETTINGS
            "storage" -> Settings.ACTION_INTERNAL_STORAGE_SETTINGS
            "apps" -> Settings.ACTION_APPLICATION_SETTINGS
            "location" -> Settings.ACTION_LOCATION_SOURCE_SETTINGS
            else -> return false to "Unsupported settings screen: $screen"
        }
        val intent = Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
        return true to "Opened Android settings ($screen)"
    }

    private fun showNotification(title: String, message: String): Pair<Boolean, String> {
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channelId = "offlinemind_alerts"
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            nm.createNotificationChannel(
                NotificationChannel(channelId, "OfflineMind Alerts", NotificationManager.IMPORTANCE_DEFAULT)
            )
        }
        val notif = NotificationCompat.Builder(context, channelId)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title.ifBlank { "OfflineMind" })
            .setContentText(message)
            .setAutoCancel(true)
            .build()
        nm.notify((System.currentTimeMillis() % 10000).toInt(), notif)
        return true to "Notification displayed"
    }

    private fun createNote(title: String, body: String): Pair<Boolean, String> {
        val key = "note_${System.currentTimeMillis()}"
        notesPrefs.edit().putString(key, "$title: $body").apply()
        return true to "Saved note '$title' on Android."
    }

    private fun searchSafFiles(query: String): Pair<Boolean, Any> {
        val treeStr = store.safTreeUri
        if (treeStr.isBlank()) {
            return false to "No folder permission granted yet. Grant a folder in the OfflineMind Companion app."
        }
        val treeUri = Uri.parse(treeStr)
        val childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(
            treeUri,
            DocumentsContract.getTreeDocumentId(treeUri)
        )
        val matches = JSONArray()
        context.contentResolver.query(
            childrenUri,
            arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE),
            null, null, null
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                val name = cursor.getString(0) ?: ""
                if (name.contains(query, ignoreCase = true) && !ProtectedPackages.isProtected(name)) {
                    matches.put(name)
                }
            }
        }
        return true to matches
    }

    private fun speakText(text: String): Pair<Boolean, String> {
        tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "offlinemind_tts")
        return true to "Spoken via Android TTS"
    }

    private fun executeAccessibility(params: JSONObject): Pair<Boolean, String> {
        val svc = OfflineMindAccessibilityService.instance
            ?: return false to "Accessibility service is not enabled by user."
        val targetPkg = params.optString("target_package")
        if (targetPkg.isNotEmpty() && ProtectedPackages.isProtected(targetPkg)) {
            return false to "Blocked: Accessibility automation is disabled for protected apps."
        }
        return svc.performApprovedAction(
            actionType = params.optString("action_type"),
            targetText = params.optString("target_text")
        )
    }
}
