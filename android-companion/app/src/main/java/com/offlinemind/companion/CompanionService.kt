package com.offlinemind.companion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.IBinder
import kotlinx.coroutines.*

/**
 * Foreground service maintaining LAN heartbeats and receiving signed commands from Desktop.
 */
class CompanionService : Service() {
    private val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private lateinit var store: SecureTokenStore
    private lateinit var client: BridgeClient
    private lateinit var controller: DeviceController

    override fun onCreate() {
        super.onCreate()
        store = SecureTokenStore(this)
        client = BridgeClient(store)
        controller = DeviceController(this, store)
        startForeground(101, buildServiceNotification())

        scope.launch {
            while (isActive) {
                if (store.isPaired()) {
                    try {
                        client.sendHeartbeat(controller.collectStatus())
                        val cmd = client.fetchNextCommand()
                        if (cmd != null) {
                            val cmdId = cmd.getString("command_id")
                            val action = cmd.getString("action")
                            val params = cmd.optJSONObject("params") ?: org.json.JSONObject()
                            val (ok, out) = controller.executeCommand(action, params)
                            client.reportResult(cmdId, ok, if (ok) out else null, if (ok) null else out.toString())
                        }
                    } catch (_: Exception) {
                    }
                }
                delay(2000)
            }
        }
    }

    private fun buildServiceNotification(): Notification {
        val channelId = "offlinemind_bridge"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(channelId, "OfflineMind Connection", NotificationManager.IMPORTANCE_LOW)
            )
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, channelId)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setContentTitle("OfflineMind Connected")
            .setContentText("Listening over trusted local Wi-Fi/LAN")
            .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .build()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
