package com.jarvis.jarvisremote

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun AttentionTab(
    baseUrl: String,
    store: TokenStore,
    onOpenScreen: (String) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val decisions = remember { mutableStateOf(listOf<AttentionDecision>()) }
    val status = remember { mutableStateOf<String?>(null) }

    fun refresh() {
        val token = store.deviceToken ?: return
        scope.launch(Dispatchers.IO) {
            val items = api.listAttention(token)
            withContext(Dispatchers.Main) {
                decisions.value = items
            }
        }
    }

    LaunchedEffect(baseUrl, store.deviceToken) {
        refresh()
    }

    Column(
        modifier = Modifier
            .padding(16.dp)
            .verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Attention Feed", style = MaterialTheme.typography.titleMedium)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { refresh() }) { Text("Refresh") }
        }
        if (decisions.value.isEmpty()) {
            Text("Keine neuen Hinweise.")
        }
        decisions.value.forEach { decision ->
            HudPanel {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(decision.message, fontWeight = FontWeight.SemiBold)
                    Text("${decision.reason} · ${decision.urgencyScore}", color = MaterialTheme.colorScheme.secondary)
                    val openAction = decision.actions.firstOrNull { it.type == "open_screen" }
                    val approvalAction = decision.actions.firstOrNull { it.type == "request_approval" }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (openAction?.target != null) {
                            Button(onClick = { onOpenScreen(openAction.target!!) }) { Text("Open") }
                        }
                        Button(onClick = {
                            val token = store.deviceToken ?: return@Button
                            scope.launch(Dispatchers.IO) {
                                api.snoozeAttention(token, decision.id, 30)
                                withContext(Dispatchers.Main) {
                                    status.value = "Snoozed 30m"
                                    refresh()
                                }
                            }
                        }) { Text("Snooze") }
                        Button(onClick = {
                            val token = store.deviceToken ?: return@Button
                            scope.launch(Dispatchers.IO) {
                                api.ackAttention(token, decision.id)
                                withContext(Dispatchers.Main) {
                                    status.value = "Acked"
                                    refresh()
                                }
                            }
                        }) { Text("Ack") }
                    }
                    if (approvalAction != null) {
                        Button(onClick = {
                            val token = store.deviceToken ?: return@Button
                            scope.launch(Dispatchers.IO) {
                                api.requestAttentionApproval(token, decision.id)
                                withContext(Dispatchers.Main) {
                                    status.value = "Approval requested"
                                    refresh()
                                }
                            }
                        }) { Text("Request Approval") }
                    }
                }
            }
        }
        if (status.value != null) {
            Text(status.value!!, color = MaterialTheme.colorScheme.secondary)
        }
        Spacer(modifier = Modifier.height(20.dp))
    }
}
