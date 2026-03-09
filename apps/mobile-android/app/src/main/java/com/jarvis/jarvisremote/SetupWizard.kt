package com.jarvis.jarvisremote

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private enum class SetupStep(val title: String) {
    SERVER("Server verbinden"),
    PAIRING("Pairing Code"),
    REGISTER("Device registrieren"),
    PERMISSIONS("Permissions"),
    DIAGNOSTICS("Diagnostics"),
    FINISH("Fertig")
}

private data class StepError(
    val title: String,
    val detail: String,
    val cause: String,
    val fixLabel: String,
    val onFix: () -> Unit,
)

private data class DiagnosticItem(
    val label: String,
    val ok: Boolean,
    val detail: String,
)

@Composable
fun SetupWizard(
    baseUrl: String,
    voiceUrl: String,
    deviceToken: String,
    store: TokenStore,
    onUpdateBase: (String) -> Unit,
    onUpdateVoice: (String) -> Unit,
    onUpdateToken: (String) -> Unit,
    onFinish: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val step = remember { mutableStateOf(SetupStep.SERVER) }
    val scrollState = rememberScrollState()

    val baseInput = remember { mutableStateOf(baseUrl) }
    val voiceInput = remember { mutableStateOf(voiceUrl) }
    val pairingCode = remember { mutableStateOf("") }
    val deviceName = remember { mutableStateOf("Jarvis Phone") }
    val tokenState = remember { mutableStateOf(deviceToken) }
    val serverStatus = remember { mutableStateOf<String?>(null) }
    val pairingStatus = remember { mutableStateOf<String?>(null) }
    val registerStatus = remember { mutableStateOf<String?>(null) }
    val errorState = remember { mutableStateOf<StepError?>(null) }

    val api = remember(baseInput.value) { JarvisApi(baseInput.value) }

    val requestPairingCode: () -> Unit = {
        pairingStatus.value = "Hole Code..."
        errorState.value = null
        scope.launch(Dispatchers.IO) {
            val result = api.startPairingCode(tokenState.value.ifBlank { null })
            withContext(Dispatchers.Main) {
                if (result.pairingCode != null) {
                    pairingCode.value = result.pairingCode
                    pairingStatus.value = "Code gueltig bis ${result.expiresAt}"
                } else {
                    pairingStatus.value = null
                    errorState.value = StepError(
                        title = "Pairing Code fehlgeschlagen",
                        detail = "HTTP ${result.statusCode} ${result.errorDetail ?: ""}".trim(),
                        cause = if (result.statusCode == 401) {
                            "Pairing erfordert einen bestehenden Device-Token"
                        } else {
                            "Pairing deaktiviert oder Server nicht erreichbar"
                        },
                        fixLabel = "Erneut versuchen",
                        onFix = { pairingStatus.value = null },
                    )
                }
            }
        }
    }

    val micGranted = remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        )
    }
    val notificationsGranted = remember {
        mutableStateOf(
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
            } else {
                true
            }
        )
    }
    val bluetoothGranted = remember {
        mutableStateOf(
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                ContextCompat.checkSelfPermission(context, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED
            } else {
                true
            }
        )
    }

    val requestMic = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        micGranted.value = granted
    }
    val requestNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        notificationsGranted.value = granted
    }
    val requestBluetooth = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        bluetoothGranted.value = granted
    }

    val diagnostics = remember { mutableStateOf(listOf<DiagnosticItem>()) }

    val runDiagnostics: () -> Unit = {
        diagnostics.value = emptyList()
        errorState.value = null
        scope.launch(Dispatchers.IO) {
            val items = mutableListOf<DiagnosticItem>()
            val healthOk = api.healthCheckNow()
            items.add(DiagnosticItem("Health", healthOk, if (healthOk) "OK" else "Fehlgeschlagen"))
            val token = tokenState.value
            if (token.isBlank()) {
                items.add(DiagnosticItem("Whoami", false, "Device Token fehlt"))
                items.add(DiagnosticItem("Events", false, "Device Token fehlt"))
                items.add(DiagnosticItem("Voice", false, "Device Token fehlt"))
            } else {
                val whoami = api.whoamiDevice(token)
                items.add(DiagnosticItem("Whoami", whoami.statusCode in 200..299, whoami.errorDetail ?: "OK"))
                val events = api.eventsPing(token)
                items.add(DiagnosticItem("Events", events.ok, events.errorDetail ?: "OK"))
                val voice = api.voicePing(token, store.responseLanguage ?: "de")
                items.add(DiagnosticItem("Voice", voice.ok, voice.errorDetail ?: "OK"))
            }
            withContext(Dispatchers.Main) {
                diagnostics.value = items
                val failed = items.firstOrNull { !it.ok }
                if (failed != null) {
                    val fixLabel = if (failed.label == "Whoami") "Neu registrieren" else "Erneut testen"
                    errorState.value = StepError(
                        title = "Diagnostics fehlgeschlagen: ${failed.label}",
                        detail = failed.detail,
                        cause = when (failed.label) {
                            "Health" -> "Server nicht erreichbar"
                            "Whoami" -> "Token ungueltig oder Server verweigert Zugriff"
                            "Events" -> "events:read scope fehlt"
                            "Voice" -> "Voice Endpoint reagiert nicht"
                            else -> "Unbekannter Fehler"
                        },
                        fixLabel = fixLabel,
                        onFix = {
                            if (failed.label == "Whoami") {
                                step.value = SetupStep.REGISTER
                            } else {
                                step.value = SetupStep.DIAGNOSTICS
                            }
                        },
                    )
                }
            }
        }
    }

    Column(
        modifier = Modifier
            .padding(16.dp)
            .verticalScroll(scrollState),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Jarvis Setup", style = MaterialTheme.typography.titleMedium)
        Text("Schritt ${step.value.ordinal + 1} von 6: ${step.value.title}")

        if (store.setupComplete) {
            HudPanel {
                Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Setup bereits abgeschlossen.")
                    Button(onClick = onFinish) { Text("Zum Dashboard") }
                }
            }
        }

        when (step.value) {
            SetupStep.SERVER -> {
                HudPanel {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Server Adresse", fontWeight = FontWeight.SemiBold)
                        OutlinedTextField(
                            value = baseInput.value,
                            onValueChange = { baseInput.value = it },
                            modifier = Modifier.fillMaxWidth(),
                            label = { Text("Base URL") },
                        )
                        OutlinedTextField(
                            value = voiceInput.value,
                            onValueChange = { voiceInput.value = it },
                            modifier = Modifier.fillMaxWidth(),
                            label = { Text("Voice URL") },
                        )
                        val recent = store.recentBaseUrls()
                        if (recent.isNotEmpty()) {
                            Text("Zuletzt verwendet", fontWeight = FontWeight.SemiBold)
                            recent.forEach { item ->
                                Button(onClick = { baseInput.value = item }) { Text(item) }
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = {
                                errorState.value = null
                                serverStatus.value = "Pruefe Verbindung..."
                                scope.launch(Dispatchers.IO) {
                                    val ok = api.healthCheckNow()
                                    withContext(Dispatchers.Main) {
                                        if (ok) {
                                            serverStatus.value = "Server erreichbar"
                                            onUpdateBase(baseInput.value.trim())
                                            onUpdateVoice(voiceInput.value.trim())
                                            store.addRecentBaseUrl(baseInput.value.trim())
                                            store.addRecentVoiceUrl(voiceInput.value.trim())
                                            step.value = SetupStep.PAIRING
                                        } else {
                                            serverStatus.value = null
                                            errorState.value = StepError(
                                                title = "Server nicht erreichbar",
                                                detail = "Keine Antwort von /health",
                                                cause = "Falsche URL oder Server offline",
                                                fixLabel = "Erneut pruefen",
                                                onFix = {
                                                    errorState.value = null
                                                    serverStatus.value = "Pruefe Verbindung..."
                                                    scope.launch(Dispatchers.IO) {
                                                        val retryOk = api.healthCheckNow()
                                                        withContext(Dispatchers.Main) {
                                                            serverStatus.value = if (retryOk) "Server erreichbar" else null
                                                            if (retryOk) {
                                                                onUpdateBase(baseInput.value.trim())
                                                                onUpdateVoice(voiceInput.value.trim())
                                                                store.addRecentBaseUrl(baseInput.value.trim())
                                                                store.addRecentVoiceUrl(voiceInput.value.trim())
                                                                step.value = SetupStep.PAIRING
                                                            }
                                                        }
                                                    }
                                                },
                                            )
                                        }
                                    }
                                }
                            }) { Text("Verbinden") }
                        }
                        if (serverStatus.value != null) {
                            Text(serverStatus.value!!)
                        }
                    }
                }
            }
            SetupStep.PAIRING -> {
                HudPanel {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Pairing Code", fontWeight = FontWeight.SemiBold)
                        OutlinedTextField(
                            value = pairingCode.value,
                            onValueChange = { pairingCode.value = it.filter { ch -> ch.isDigit() } },
                            modifier = Modifier.fillMaxWidth(),
                            label = { Text("6-stelliger Code") },
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = { requestPairingCode() }) { Text("Code anfordern") }
                            Button(onClick = { step.value = SetupStep.REGISTER }) { Text("Weiter") }
                        }
                        if (pairingStatus.value != null) {
                            Text(pairingStatus.value!!)
                        }
                    }
                }
            }
            SetupStep.REGISTER -> {
                HudPanel {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Device registrieren", fontWeight = FontWeight.SemiBold)
                        OutlinedTextField(
                            value = deviceName.value,
                            onValueChange = { deviceName.value = it },
                            modifier = Modifier.fillMaxWidth(),
                            label = { Text("Device Name") },
                        )
                        Button(onClick = {
                            if (pairingCode.value.trim().isBlank()) {
                                errorState.value = StepError(
                                    title = "Pairing Code fehlt",
                                    detail = "Bitte 6-stelligen Code eingeben",
                                    cause = "Code nicht vorhanden",
                                    fixLabel = "Zurueck",
                                    onFix = { step.value = SetupStep.PAIRING },
                                )
                                return@Button
                            }
                            registerStatus.value = "Registriere Device..."
                            errorState.value = null
                            scope.launch(Dispatchers.IO) {
                                val registered = api.registerDevice(pairingCode.value.trim(), deviceName.value.trim().ifBlank { "Jarvis Phone" })
                                withContext(Dispatchers.Main) {
                                    val response = registered.response
                                    if (response != null) {
                                        tokenState.value = response.token
                                        store.deviceToken = response.token
                                        onUpdateToken(response.token)
                                        registerStatus.value = "Device registriert"
                                        step.value = SetupStep.PERMISSIONS
                                    } else {
                                        registerStatus.value = null
                                        errorState.value = StepError(
                                            title = "Registrierung fehlgeschlagen",
                                            detail = "HTTP ${registered.statusCode} ${registered.errorDetail ?: ""}".trim(),
                                            cause = "Falscher Code, Code abgelaufen oder Server blockiert",
                                            fixLabel = "Neuen Code",
                                            onFix = { step.value = SetupStep.PAIRING },
                                        )
                                    }
                                }
                            }
                        }) { Text("Registrieren") }
                        if (registerStatus.value != null) {
                            Text(registerStatus.value!!)
                        }
                    }
                }
            }
            SetupStep.PERMISSIONS -> {
                HudPanel {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Permissions", fontWeight = FontWeight.SemiBold)
                        PermissionRow("Mikrofon", micGranted.value) {
                            requestMic.launch(Manifest.permission.RECORD_AUDIO)
                        }
                        PermissionRow("Benachrichtigungen", notificationsGranted.value) {
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                                requestNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
                            }
                        }
                        PermissionRow("Bluetooth", bluetoothGranted.value) {
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                                requestBluetooth.launch(Manifest.permission.BLUETOOTH_CONNECT)
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = {
                                if (micGranted.value && notificationsGranted.value && bluetoothGranted.value) {
                                    step.value = SetupStep.DIAGNOSTICS
                                } else {
                                    errorState.value = StepError(
                                        title = "Permissions fehlen",
                                        detail = "Mindestens eine Berechtigung nicht gewaehrt",
                                        cause = "Ohne Mikrofon/Benachrichtigungen funktioniert Jarvis nicht",
                                        fixLabel = "App-Einstellungen",
                                        onFix = { openAppSettings(context) },
                                    )
                                }
                            }) { Text("Weiter") }
                        }
                    }
                }
            }
            SetupStep.DIAGNOSTICS -> {
                HudPanel {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Diagnostics", fontWeight = FontWeight.SemiBold)
                        Button(onClick = { runDiagnostics() }) { Text("Diagnostics starten") }
                        diagnostics.value.forEach { item ->
                            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(item.label)
                                StatusPill(label = if (item.ok) "OK" else "FEHLER", status = if (item.ok) "ok" else "error")
                            }
                            Text(item.detail, color = MaterialTheme.colorScheme.secondary)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = { step.value = SetupStep.FINISH }) { Text("Weiter") }
                        }
                    }
                }
            }
            SetupStep.FINISH -> {
                HudPanel {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("Fertig", fontWeight = FontWeight.SemiBold)
                        Text("Setup abgeschlossen. Jarvis ist bereit.")
                        Button(onClick = {
                            store.setupComplete = true
                            onFinish()
                        }) { Text("Zum Dashboard") }
                    }
                }
            }
        }

        if (errorState.value != null) {
            ErrorCard(errorState.value!!)
        }

        Spacer(modifier = Modifier.height(16.dp))
    }
}

@Composable
private fun PermissionRow(label: String, granted: Boolean, onFix: () -> Unit) {
    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
        Column(modifier = Modifier.weight(1f)) {
            Text(label)
            Text(if (granted) "Erlaubt" else "Nicht erlaubt")
        }
        Button(onClick = onFix) { Text(if (granted) "OK" else "Zulassen") }
    }
}

@Composable
private fun ErrorCard(error: StepError) {
    HudPanel {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            StatusPill(label = "Fehler", status = "error")
            Text(error.title, fontWeight = FontWeight.SemiBold)
            Text("Was passiert ist: ${error.detail}")
            Text("Wahrscheinliche Ursache: ${error.cause}")
            Button(onClick = error.onFix) { Text(error.fixLabel) }
        }
    }
}

private fun openAppSettings(context: Context) {
    val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
    intent.data = Uri.parse("package:${context.packageName}")
    context.startActivity(intent)
}




