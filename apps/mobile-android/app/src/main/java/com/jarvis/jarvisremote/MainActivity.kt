package com.jarvis.jarvisremote

import android.Manifest
import android.content.BroadcastReceiver
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.net.Uri
import android.os.Bundle
import android.os.Build
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.ScrollableTabRow
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.workDataOf
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale
import java.util.concurrent.TimeUnit
object VoiceSessionSignal {
    val state = mutableStateOf("IDLE")
    val transcript = mutableStateOf("")
    val assistant = mutableStateOf("")
    fun updateState(value: String) {
        state.value = value
    }
    fun updateTranscript(value: String) {
        transcript.value = value
    }
    fun updateAssistant(value: String) {
        assistant.value = value
    }
}

class MainActivity : ComponentActivity() {
    private val tokenStore by lazy { TokenStore(this) }
    private val voiceReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                JarvisWakeService.ACTION_VOICE_STATE -> {
                    val state = intent.getStringExtra(JarvisWakeService.EXTRA_VOICE_STATE) ?: return
                    VoiceSessionSignal.updateState(state)
                }
                JarvisWakeService.ACTION_VOICE_TRANSCRIPT -> {
                    val transcript = intent.getStringExtra(JarvisWakeService.EXTRA_TRANSCRIPT) ?: return
                    VoiceSessionSignal.updateTranscript(transcript)
                }
                JarvisWakeService.ACTION_VOICE_ASSISTANT -> {
                    val text = intent.getStringExtra(JarvisWakeService.EXTRA_ASSISTANT_TEXT) ?: return
                    VoiceSessionSignal.updateAssistant(text)
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        ContextCompat.registerReceiver(
            this,
            voiceReceiver,
            IntentFilter().apply {
                addAction(JarvisWakeService.ACTION_VOICE_STATE)
                addAction(JarvisWakeService.ACTION_VOICE_TRANSCRIPT)
                addAction(JarvisWakeService.ACTION_VOICE_ASSISTANT)
            },
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        setContent {
            JarvisRemoteApp()
        }
    }

    override fun onStop() {
        super.onStop()
        val intent = Intent(this, JarvisWakeService::class.java).apply {
            action = JarvisWakeService.ACTION_STOP_CONVERSATION
        }
        stopService(intent)
    }

    override fun onDestroy() {
        unregisterReceiver(voiceReceiver)
        super.onDestroy()
    }
}

private fun getLastKnownLocation(context: Context): Location? {
    val fineGranted = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
    val coarseGranted = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
    if (!fineGranted && !coarseGranted) {
        return null
    }
    val manager = context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager ?: return null
    val providers = manager.getProviders(true)
    var best: Location? = null
    for (provider in providers) {
        val location = manager.getLastKnownLocation(provider) ?: continue
        if (best == null || location.accuracy < best.accuracy) {
            best = location
        }
    }
    return best
}

private fun sanitizeResponseText(text: String): String {
    val trimmed = text.trim()
    var cleaned = trimmed
    val tailPatterns = listOf(
        Regex("\\s+und\\s+\\d+\\.?$", RegexOption.IGNORE_CASE),
        Regex("\\s+and\\s+\\d+\\.?$", RegexOption.IGNORE_CASE),
    )
    for (pattern in tailPatterns) {
        cleaned = pattern.replace(cleaned, "").trimEnd()
    }
    cleaned = cleaned.replace(Regex("\\b(und|and)\\s+\\d+\\b", RegexOption.IGNORE_CASE), "").replace("  ", " ").trim()
    return cleaned
}

private fun deriveSetupUrl(apiBaseUrl: String): String {
    val normalized = apiBaseUrl.trim().removeSuffix("/")
    if (normalized.contains(":8000")) {
        return normalized.replace(":8000", ":3000") + "/setup"
    }
    return "$normalized/setup"
}
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun JarvisRemoteApp() {
    val context = LocalContext.current
    val store = remember { TokenStore(context) }
    val tabs = listOf("Setup", "Control", "Attention", "Integrations", "Vault", "Trading", "Approvals", "HUD")
    val selectedTab = remember { mutableStateOf(0) }
    val baseUrl = remember { mutableStateOf(store.baseUrl ?: "http://10.0.2.2:8000") }
    val voiceUrl = remember { mutableStateOf(store.voiceUrl ?: "ws://10.0.2.2:7000/ws/voice") }
    val deviceToken = remember { mutableStateOf(store.deviceToken ?: "") }

    LaunchedEffect(baseUrl.value) {
        val work = PeriodicWorkRequestBuilder<ApprovalWorker>(15, TimeUnit.MINUTES)
            .setInputData(workDataOf("base_url" to baseUrl.value))
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            "jarvis-approval-poll",
            ExistingPeriodicWorkPolicy.UPDATE,
            work,
        )
    }

    HudTheme {
        HudBackground {
            Scaffold(
                containerColor = Color.Transparent,
                contentColor = MaterialTheme.colorScheme.onBackground,
                topBar = {
                    Column(modifier = Modifier.fillMaxWidth()) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 16.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                "JARVIS ? Handheld AI",
                                style = MaterialTheme.typography.titleMedium,
                                color = MaterialTheme.colorScheme.onBackground,
                            )
                        }
                        ScrollableTabRow(
                            selectedTabIndex = selectedTab.value,
                            containerColor = Color.Transparent,
                            contentColor = MaterialTheme.colorScheme.onBackground,
                            edgePadding = 8.dp,
                        ) {
                            tabs.forEachIndexed { index, title ->
                                Tab(
                                    selected = selectedTab.value == index,
                                    onClick = { selectedTab.value = index },
                                    text = { Text(title, fontSize = 12.sp) },
                                )
                            }
                        }
                    }
                },
            ) { padding ->
                Column(modifier = Modifier.padding(padding)) {
                    when (selectedTab.value) {
                        0 -> SetupTab(baseUrl, voiceUrl, deviceToken, store)
                        1 -> ControlTab(baseUrl.value, store)
                        2 -> AttentionTab(baseUrl.value, store) { target ->
                            val mapping = mapOf(
                                "control" to 1,
                                "attention" to 2,
                                "integrations" to 3,
                                "calendar" to 3,
                                "email" to 3,
                                "followups" to 3,
                                "vault" to 4,
                                "trading" to 5,
                                "approvals" to 6,
                                "hud" to 7,
                            )
                            mapping[target]?.let { selectedTab.value = it }
                        }
                        3 -> IntegrationsTab(baseUrl.value, store)
                        4 -> VaultTab(baseUrl.value, store)
                        5 -> TradingTab(baseUrl.value, store)
                        6 -> ApprovalsTab(baseUrl.value, store)
                        7 -> HudTab(baseUrl.value, store)
                    }
                }
            }
        }
    }
}
@Composable
fun SetupTab(
    baseUrl: androidx.compose.runtime.MutableState<String>,
    voiceUrl: androidx.compose.runtime.MutableState<String>,
    deviceToken: androidx.compose.runtime.MutableState<String>,
    store: TokenStore,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl.value) { JarvisApi(baseUrl.value) }
    val responseLanguage = remember { mutableStateOf(store.responseLanguage ?: "de") }
    val pairingCode = remember { mutableStateOf("") }
    val registerStatus = remember { mutableStateOf<String?>(null) }
    val deviceNameState = remember { mutableStateOf("Jarvis Phone") }
    val scrollState = rememberScrollState()
    val connectors = remember { mutableStateOf(listOf<JarvisApi.OAuthAccount>()) }
    val connectorStatus = remember { mutableStateOf<String?>(null) }
    val connectorError = remember { mutableStateOf<String?>(null) }
    val bluetoothModeEnabled = remember { mutableStateOf(store.bluetoothHeadsetMode) }
    val bluetoothPermissionGranted = remember {
        mutableStateOf(
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                ContextCompat.checkSelfPermission(context, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED
            } else {
                true
            }
        )
    }
    val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager

    fun maskToken(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.isBlank()) return ""
        return if (trimmed.length <= 8) "****" else "****" + trimmed.takeLast(6)
    }

    LaunchedEffect(Unit) {
        deviceToken.value = store.deviceToken ?: ""
        voiceUrl.value = store.voiceUrl ?: voiceUrl.value
    }

    val qrLauncher = rememberLauncherForActivityResult(ScanContract()) { result ->
        val contents = result.contents?.trim()?.replace("\n", "")?.replace("\r", "")
        if (contents.isNullOrBlank()) {
            Toast.makeText(context, "Kein QR-Code erkannt.", Toast.LENGTH_SHORT).show()
            return@rememberLauncherForActivityResult
        }
        if (contents.startsWith("jarvis-pair:")) {
            val pairingToken = contents.removePrefix("jarvis-pair:").trim()
            if (pairingToken.isBlank()) {
                Toast.makeText(context, "Ungueltiger Pairing-QR.", Toast.LENGTH_SHORT).show()
                return@rememberLauncherForActivityResult
            }
            registerStatus.value = "Pairing wird abgeschlossen..."
            scope.launch(Dispatchers.IO) {
                val pairResult = api.completeDevicePairing(pairingToken)
                withContext(Dispatchers.Main) {
                    if (pairResult.response != null) {
                        val newToken = pairResult.response.deviceToken
                        store.deviceToken = newToken
                        deviceToken.value = newToken
                        registerStatus.value = "Pairing abgeschlossen. Token gespeichert."
                        Toast.makeText(context, "Device gekoppelt.", Toast.LENGTH_SHORT).show()
                    } else {
                        registerStatus.value = "Pairing fehlgeschlagen: ${pairResult.statusCode} ${pairResult.errorDetail ?: ""}".trim()
                    }
                }
            }
        } else {
            deviceToken.value = contents
            store.deviceToken = contents
            registerStatus.value = "Device Token aus QR gespeichert."
            Toast.makeText(context, "Device Token gesetzt.", Toast.LENGTH_SHORT).show()
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            val options = ScanOptions().apply {
                setPrompt("Scan device token QR")
                setBeepEnabled(true)
            }
            qrLauncher.launch(options)
        }
    }

    val bluetoothPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        bluetoothPermissionGranted.value = granted
        if (granted) {
            store.bluetoothHeadsetMode = bluetoothModeEnabled.value
        }
    }

    Column(
        modifier = Modifier.padding(16.dp).verticalScroll(scrollState),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("Setup", style = MaterialTheme.typography.titleMedium)
        Text("Verbinde dieses Telefon mit deinem Jarvis-Server. Keine Logins, nur ein Owner.")

        HudPanel {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Server", fontWeight = FontWeight.SemiBold)
                OutlinedTextField(
                    value = baseUrl.value,
                    onValueChange = {
                        baseUrl.value = it
                        store.baseUrl = it
                    },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Base URL (z.B. http://100.x.x.x:8000)") },
                )
                OutlinedTextField(
                    value = voiceUrl.value,
                    onValueChange = {
                        voiceUrl.value = it
                        store.voiceUrl = it
                    },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Voice URL (WS, z.B. ws://100.x.x.x:7000/ws/voice)") },
                )
                Text("Pairing", fontWeight = FontWeight.SemiBold)
                OutlinedTextField(
                    value = pairingCode.value,
                    onValueChange = { pairingCode.value = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Pairing Code (6-stellig)") },
                )
                OutlinedTextField(
                    value = deviceNameState.value,
                    onValueChange = { deviceNameState.value = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Device Name") },
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        val setupUrl = deriveSetupUrl(baseUrl.value)
                        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(setupUrl))
                        context.startActivity(intent)
                    }) {
                        Text("QR-Setup oeffnen")
                    }
                    Button(onClick = {
                        if (ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                            val options = ScanOptions().apply {
                                setPrompt("Scan Jarvis Pairing QR")
                                setBeepEnabled(true)
                            }
                            qrLauncher.launch(options)
                        } else {
                            permissionLauncher.launch(Manifest.permission.CAMERA)
                        }
                    }) {
                        Text("QR scannen")
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        val code = pairingCode.value.replace(" ", "").trim()
                        if (code.length < 6) {
                            Toast.makeText(context, "Bitte 6-stelligen Pairing-Code eingeben.", Toast.LENGTH_SHORT).show()
                            return@Button
                        }
                        registerStatus.value = "Registriere Device..."
                        scope.launch(Dispatchers.IO) {
                            val result = api.registerDevice(code, deviceNameState.value.trim().ifBlank { "Jarvis Phone" })
                            withContext(Dispatchers.Main) {
                                if (result.response != null) {
                                    store.deviceToken = result.response.token
                                    deviceToken.value = result.response.token
                                    registerStatus.value = "Device registriert und Token gespeichert."
                                } else {
                                    registerStatus.value = "Fehler: ${result.statusCode} ${result.errorDetail ?: ""}".trim()
                                }
                            }
                        }
                    }) {
                        Text("Device registrieren")
                    }
                }
                if (deviceToken.value.isNotBlank()) {
                    Text("Device Token gespeichert: ${maskToken(deviceToken.value)}")
                }

Text("App v${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})", color = MaterialTheme.colorScheme.secondary)
            }
        }

        HudPanel {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Connectors (optional)", fontWeight = FontWeight.SemiBold)
                Text("Google Kalender braucht die Server-Variablen GOOGLE_CLIENT_ID/SECRET.")
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        scope.launch(Dispatchers.IO) {
                            val deviceTokenValue = store.deviceToken
                            if (deviceTokenValue == null) {
                                withContext(Dispatchers.Main) {
                                    connectorError.value = "Device token fehlt"
                                }
                                return@launch
                            }
                            val list = api.listConnectors(deviceTokenValue)
                            withContext(Dispatchers.Main) {
                                connectors.value = list
                            }
                        }
                    }) { Text("Refresh") }
                    Button(onClick = {
                        scope.launch {
                            val deviceTokenValue = store.deviceToken
                            if (deviceTokenValue == null) {
                                connectorError.value = "Device token fehlt"
                                return@launch
                            }
                            connectorError.value = null
                            connectorStatus.value = "Requesting OAuth URL..."
                            val result = withContext(Dispatchers.IO) {
                                api.startConnector(deviceTokenValue, "google")
                            }
                            if (result.authUrl != null) {
                                connectorStatus.value = "Opening Google OAuth..."
                                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(result.authUrl))
                                context.startActivity(intent)
                            } else {
                                connectorStatus.value = null
                                connectorError.value = result.errorDetail ?: "HTTP ${result.statusCode}"
                            }
                        }
                    }) { Text("Connect Google") }
                }
                if (connectorStatus.value != null) {
                    Text("Status: ${connectorStatus.value}")
                }
                if (connectorError.value != null) {
                    Text("Error: ${connectorError.value}")
                }
                if (connectors.value.isNotEmpty()) {
                    Text("Connected: ${connectors.value.joinToString { it.provider }}")
                } else {
                    Text("Connected: none")
                }
            }
        }

        HudPanel {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Antwortsprache", fontWeight = FontWeight.SemiBold)
                Text("Diese Sprache wird fuer Textbefehle verwendet.")
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        responseLanguage.value = "de"
                        store.responseLanguage = "de"
                    }) { Text("Deutsch") }
                    Button(onClick = {
                        responseLanguage.value = "en"
                        store.responseLanguage = "en"
                    }) { Text("English") }
                }
            }
        }

        HudPanel {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Audio", fontWeight = FontWeight.SemiBold)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("Bluetooth-Headset Modus")
                        Text("Optimiert Aufnahme und Ausgabe fuer Headsets.")
                    }
                    Switch(
                        checked = bluetoothModeEnabled.value,
                        onCheckedChange = { enabled ->
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && !bluetoothPermissionGranted.value) {
                                bluetoothModeEnabled.value = enabled
                                bluetoothPermissionLauncher.launch(Manifest.permission.BLUETOOTH_CONNECT)
                                return@Switch
                            }
                            bluetoothModeEnabled.value = enabled
                            store.bluetoothHeadsetMode = enabled
                        },
                        colors = SwitchDefaults.colors(
                            checkedThumbColor = MaterialTheme.colorScheme.primary,
                        ),
                    )
                }
            }
        }
    }
}
@Composable
fun ControlTab(baseUrl: String, store: TokenStore) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val hueScenes = remember { mutableStateOf(listOf<HueScene>()) }
    val input = remember { mutableStateOf("") }
    val lastResponse = remember { mutableStateOf<String?>(null) }
    val lastError = remember { mutableStateOf<String?>(null) }
    val responseLang = store.responseLanguage ?: Locale.getDefault().language
    val voiceState = VoiceSessionSignal.state.value
    val displayState = when (voiceState) {
        "SENDING_AUDIO" -> "LISTENING"
        "LISTENING_USER" -> "LISTENING"
        "WAITING_USER" -> "WAITING"
        else -> voiceState
    }
    val voiceTranscript = VoiceSessionSignal.transcript.value
    val voiceAssistant = VoiceSessionSignal.assistant.value
    val sessionActive = voiceState != "IDLE"
    val audioPermissionGranted = remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        )
    }
    val locationPermissionGranted = remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
                ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        )
    }

    val locationPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        locationPermissionGranted.value = granted
    }
    val audioPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        audioPermissionGranted.value = granted
        if (granted) {
            val intent = Intent(context, JarvisWakeService::class.java).apply {
                action = JarvisWakeService.ACTION_START_PTT
            }
            ContextCompat.startForegroundService(context, intent)
        }
    }

    fun sendCommand(text: String) {
        val token = store.deviceToken ?: return
        scope.launch(Dispatchers.IO) {
            val location = getLastKnownLocation(context)
            if (location != null) {
                api.updateLocation(
                    token,
                    location.latitude,
                    location.longitude,
                    location.accuracy.toDouble(),
                    "gps",
                )
            }
            val result = api.sendCommand(token, text, responseLang)
            if (result.response?.text == null) {
                scope.launch(Dispatchers.Main) {
                    lastError.value = "Keine Antwort (${result.statusCode})."
                    lastResponse.value = result.rawBody
                    Toast.makeText(context, "Keine Antwort vom Server.", Toast.LENGTH_SHORT).show()
                }
                return@launch
            }
            val responseText = sanitizeResponseText(result.response.text)
            scope.launch(Dispatchers.Main) {
                lastError.value = null
                lastResponse.value = responseText
            }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Conversation", style = MaterialTheme.typography.titleMedium)
        HudPanel {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    PulseRing(modifier = Modifier.size(64.dp))
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text("Voice State: $displayState", fontWeight = FontWeight.Medium)
                        StatusPill(label = displayState, status = displayState)
                    }
                }
                Waveform()
                if (voiceTranscript.isNotBlank()) {
                    Text("Heard: $voiceTranscript")
                }
                if (voiceAssistant.isNotBlank()) {
                    Text("Jarvis: $voiceAssistant")
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        if (sessionActive) {
                            val intent = Intent(context, JarvisWakeService::class.java).apply {
                                action = JarvisWakeService.ACTION_STOP_CONVERSATION
                            }
                            context.stopService(intent)
                            return@Button
                        }
                        if (!audioPermissionGranted.value) {
                            audioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                            return@Button
                        }
                        val intent = Intent(context, JarvisWakeService::class.java).apply {
                            action = JarvisWakeService.ACTION_START_PTT
                        }
                        ContextCompat.startForegroundService(context, intent)
                    }) { Text("Push to Talk") }
                    if (sessionActive) {
                        Button(onClick = {
                            val intent = Intent(context, JarvisWakeService::class.java).apply {
                                action = JarvisWakeService.ACTION_STOP_CONVERSATION
                            }
                            context.stopService(intent)
                        }) { Text("Stop") }
                    }
                }
            }
        }
        HudPanel {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("Quick Actions", fontWeight = FontWeight.Medium)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        val token = store.deviceToken ?: return@Button
                        scope.launch(Dispatchers.IO) {
                            val scenes = api.listHueScenes(token)
                            withContext(Dispatchers.Main) {
                                hueScenes.value = scenes
                            }
                        }
                    }) { Text("Hue Scenes") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    hueScenes.value.take(3).forEach { scene ->
                        Button(onClick = {
                            val token = store.deviceToken ?: return@Button
                            scope.launch(Dispatchers.IO) {
                                api.hueAction(token, HueActionRequest(sceneId = scene.id))
                            }
                        }) { Text(scene.name) }
                    }
                }
            }
        }
        HudPanel {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("Session Log", fontWeight = FontWeight.Medium)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { DebugLog.clear() }) { Text("Clear") }
                }
                if (DebugLog.lines.isNotEmpty()) {
                    LazyColumn(
                        contentPadding = PaddingValues(4.dp),
                        modifier = Modifier.height(200.dp),
                    ) {
                        items(DebugLog.lines) { line ->
                            Text(line, fontSize = 12.sp)
                        }
                    }
                } else {
                    Text("No logs yet.")
                }
            }
        }
        OutlinedTextField(
            value = input.value,
            onValueChange = { input.value = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Tippe deinen Wunsch") },
        )
        Button(onClick = {
            if (!locationPermissionGranted.value) {
                locationPermissionLauncher.launch(Manifest.permission.ACCESS_FINE_LOCATION)
            }
            sendCommand(input.value)
        }) {
            Text("Send")
        }
        if (lastError.value != null) {
            Text("Letzter Fehler: ${lastError.value}")
        }
        if (lastResponse.value != null) {
            Text("Letzte Antwort: ${lastResponse.value}")
        }
        Spacer(modifier = Modifier.weight(1f))
        Text("Press Talk to engage", fontWeight = FontWeight.Medium)
    }
}
@Composable
fun HudTab(baseUrl: String, store: TokenStore) {
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val hueScenes = remember { mutableStateOf(listOf<HueScene>()) }
    val approvals = remember { mutableStateOf(listOf<ApprovalRequest>()) }
    val cards = remember { mutableStateOf(listOf<HudCard>()) }

    Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = {
                val deviceToken = store.deviceToken ?: return@Button
                scope.launch(Dispatchers.IO) {
                    approvals.value = api.listApprovals(deviceToken)
                }
            }) {
                Text("Refresh Approvals")
            }
            Button(onClick = {
                val deviceToken = store.deviceToken ?: return@Button
                scope.launch(Dispatchers.IO) {
                    cards.value = api.listHudCards(deviceToken)
                }
            }) {
                Text("Refresh HUD")
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            HudTile(label = "Approvals", value = approvals.value.size.toString())
            HudTile(label = "HUD Cards", value = cards.value.size.toString())
        }
        Text("Approvals", fontWeight = FontWeight.Bold)
        LazyColumn(contentPadding = PaddingValues(4.dp)) {
            items(approvals.value) { approval ->
                Column(modifier = Modifier.fillMaxWidth().padding(8.dp)) {
                    Text("${approval.actionType} (id ${approval.id})", fontWeight = FontWeight.Medium)
                    Text(approval.summary)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = {
                            scope.launch(Dispatchers.IO) {
                                api.approve(approval.id, store.deviceToken)
                            }
                        }) { Text("Approve") }
                        Button(onClick = {
                            scope.launch(Dispatchers.IO) {
                                api.reject(approval.id, store.deviceToken)
                            }
                        }) { Text("Reject") }
                    }
                }
            }
        }
        Text("HUD Cards", fontWeight = FontWeight.Bold)
        LazyColumn(contentPadding = PaddingValues(4.dp)) {
            items(cards.value) { card ->
                Column(modifier = Modifier.fillMaxWidth().padding(8.dp)) {
                    Text(card.cardType, fontWeight = FontWeight.Medium)
                    Text(card.payload.toString())
                }
            }
        }
    }
}



@Composable
fun ApprovalsTab(baseUrl: String, store: TokenStore) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val hueScenes = remember { mutableStateOf(listOf<HueScene>()) }
    val approvals = remember { mutableStateOf(listOf<ApprovalRequest>()) }
    val selectedId = remember { mutableStateOf<Int?>(null) }
    val error = remember { mutableStateOf<String?>(null) }

    fun refresh() {
        scope.launch(Dispatchers.IO) {
            val token = store.deviceToken
            if (token.isNullOrBlank()) {
                withContext(Dispatchers.Main) {
                    error.value = "Device token fehlt"
                }
                return@launch
            }
            val list = api.listApprovals(token)
            withContext(Dispatchers.Main) {
                approvals.value = list
                error.value = null
                if (selectedId.value != null && list.none { it.id == selectedId.value }) {
                    selectedId.value = null
                }
            }
        }
    }

    Column(
        modifier = Modifier.padding(16.dp).verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Approvals", style = MaterialTheme.typography.titleMedium)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { refresh() }) { Text("Refresh") }
        }
        if (error.value != null) {
            Text("Error: ${error.value}")
        }
        if (approvals.value.isEmpty()) {
            Text("Keine offenen Freigaben")
        }
        approvals.value.forEach { approval ->
            ApprovalCard(
                title = approval.summary,
                subtitle = "Type: ${approval.actionType}",
                risk = approval.riskLabel ?: "unbekannt",
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Status: ${approval.status}")
                    Button(onClick = { selectedId.value = if (selectedId.value == approval.id) null else approval.id }) {
                        Text(if (selectedId.value == approval.id) "Details ausblenden" else "Details")
                    }
                    if (selectedId.value == approval.id) {
                        Text("Payload: ${approval.payload}")
                        if (!approval.rollbackHint.isNullOrBlank()) {
                            Text("Rollback: ${approval.rollbackHint}")
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = {
                                scope.launch(Dispatchers.IO) {
                                    api.approve(approval.id, store.deviceToken)
                                    refresh()
                                }
                            }) { Text("Approve") }
                            Button(onClick = {
                                scope.launch(Dispatchers.IO) {
                                    api.reject(approval.id, store.deviceToken)
                                    refresh()
                                }
                            }) { Text("Reject") }
                        }
                    }
                }
            }
        }
    }
}






