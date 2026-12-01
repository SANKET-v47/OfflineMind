package com.offlinemind.companion

import android.content.Intent
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = SecureTokenStore(this)
        val client = BridgeClient(store)

        setContent {
            MaterialTheme {
                var serverUrl by remember { mutableStateOf(store.serverUrl.ifBlank { "https://192.168.1.100:8770" }) }
                var pairingPin by remember { mutableStateOf("") }
                var tokenInput by remember { mutableStateOf("") }
                var statusText by remember { mutableStateOf(if (store.isPaired()) "Paired (${store.deviceId})" else "Not Paired") }
                val scope = rememberCoroutineScope()

                val folderPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
                    if (uri != null) {
                        contentResolver.takePersistableUriPermission(
                            uri,
                            Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        )
                        store.safTreeUri = uri.toString()
                        statusText = "Granted folder access: ${uri.lastPathSegment}"
                    }
                }

                Column(modifier = Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("OfflineMind Android Companion", style = MaterialTheme.typography.headlineSmall)
                    Text("Status: $statusText")

                    OutlinedTextField(
                        value = serverUrl,
                        onValueChange = { serverUrl = it },
                        label = { Text("Desktop LAN Bridge URL") },
                        modifier = Modifier.fillMaxWidth()
                    )
                    OutlinedTextField(
                        value = pairingPin,
                        onValueChange = { pairingPin = it },
                        label = { Text("6-Digit Pairing PIN") },
                        modifier = Modifier.fillMaxWidth()
                    )
                    Button(onClick = {
                        scope.launch(Dispatchers.IO) {
                            val (ok, msg) = client.requestPairing(serverUrl, pairingPin)
                            statusText = if (ok) "Pending desktop approval: $msg" else "Error: $msg"
                        }
                    }, modifier = Modifier.fillMaxWidth()) {
                        Text("Request Pairing")
                    }

                    OutlinedTextField(
                        value = tokenInput,
                        onValueChange = { tokenInput = it },
                        label = { Text("Approved Device Token (from Desktop Dashboard)") },
                        modifier = Modifier.fillMaxWidth()
                    )
                    Button(onClick = {
                        store.bearerToken = tokenInput.trim()
                        startForegroundService(Intent(this@MainActivity, CompanionService::class.java))
                        statusText = "Connected (${store.deviceId})"
                    }, modifier = Modifier.fillMaxWidth()) {
                        Text("Activate Secure Connection")
                    }

                    HorizontalDivider()

                    Button(onClick = { folderPicker.launch(null) }, modifier = Modifier.fillMaxWidth()) {
                        Text("Grant Permitted Folder Access (SAF)")
                    }
                    Button(onClick = {
                        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    }, modifier = Modifier.fillMaxWidth()) {
                        Text("Accessibility Automation Settings (Opt-In)")
                    }
                    OutlinedButton(onClick = {
                        scope.launch(Dispatchers.IO) {
                            client.disconnect()
                            stopService(Intent(this@MainActivity, CompanionService::class.java))
                            statusText = "Disconnected"
                        }
                    }, modifier = Modifier.fillMaxWidth()) {
                        Text("Disconnect from Desktop")
                    }
                }
            }
        }
    }
}
