package com.jarvis.jarvisremote

import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun VaultTab(baseUrl: String, store: TokenStore) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val selectedUri = remember { mutableStateOf<Uri?>(null) }
    val status = remember { mutableStateOf<String?>(null) }
    val assets = remember { mutableStateOf(listOf<FileAssetRead>()) }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            selectedUri.value = uri
            status.value = "File selected"
        }
    }

    Column(
        modifier = Modifier.padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Vault", style = MaterialTheme.typography.titleMedium)
        HudPanel {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { picker.launch(arrayOf("*/*")) }) { Text("Pick File") }
                    Button(onClick = {
                        val token = store.deviceToken ?: return@Button
                        val uri = selectedUri.value ?: return@Button
                        scope.launch(Dispatchers.IO) {
                            val ok = api.uploadVaultFile(context, token, uri)
                            withContext(Dispatchers.Main) {
                                status.value = if (ok) "Upload complete" else "Upload failed"
                                Toast.makeText(context, status.value, Toast.LENGTH_SHORT).show()
                            }
                        }
                    }) { Text("Upload") }
                }
                if (status.value != null) {
                    Text(status.value ?: "")
                }
            }
        }
        HudPanel {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        val token = store.deviceToken ?: return@Button
                        scope.launch(Dispatchers.IO) {
                            val list = api.listVaultAssets(token, inbox = true)
                            withContext(Dispatchers.Main) { assets.value = list }
                        }
                    }) { Text("Refresh Inbox") }
                }
                LazyColumn(contentPadding = PaddingValues(4.dp)) {
                    items(assets.value) { asset ->
                        Column(modifier = Modifier.fillMaxWidth().padding(6.dp)) {
                            Text("${asset.id} - ${asset.originalPath}", fontWeight = FontWeight.Medium)
                            Text("${asset.mime} | ${asset.size} bytes")
                        }
                    }
                }
            }
        }
    }
}
