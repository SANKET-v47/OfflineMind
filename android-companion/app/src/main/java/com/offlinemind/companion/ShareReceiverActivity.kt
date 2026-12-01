package com.offlinemind.companion

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/**
 * Receives Android Share Sheet text/links and forwards safe content to OfflineMind Desktop.
 */
class ShareReceiverActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent?.action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val sharedText = intent.getStringExtra(Intent.EXTRA_TEXT) ?: ""
            val title = intent.getStringExtra(Intent.EXTRA_SUBJECT) ?: "Shared from Android"
            if (sharedText.isNotBlank()) {
                val store = SecureTokenStore(this)
                val client = BridgeClient(store)
                CoroutineScope(Dispatchers.IO).launch {
                    val ok = client.shareContent(title, sharedText, callingPackage)
                    runOnUiThread {
                        Toast.makeText(
                            this@ShareReceiverActivity,
                            if (ok) "Sent to OfflineMind" else "Share blocked or not paired",
                            Toast.LENGTH_SHORT
                        ).show()
                        finish()
                    }
                }
                return
            }
        }
        finish()
    }
}
