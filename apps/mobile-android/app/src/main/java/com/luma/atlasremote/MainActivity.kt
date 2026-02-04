package com.luma.atlasremote

import android.Manifest
import android.content.Intent
import android.os.Bundle
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.workDataOf
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.util.Locale
import java.util.concurrent.TimeUnit

class MainActivity : ComponentActivity(), TextToSpeech.OnInitListener {
    private var tts: TextToSpeech? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        tts = TextToSpeech(this, this)

        setContent {
            AtlasRemoteApp()
        }
    }

    override fun onDestroy() {
        tts?.shutdown()
        super.onDestroy()
    }

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            tts?.language = Locale.getDefault()
        }
    }

    fun speak(text: String) {
        tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "atlas-tts")
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AtlasRemoteApp() {
    val context = LocalContext.current
    val store = remember { TokenStore(context) }
    val scope = rememberCoroutineScope()
    val tabs = listOf("Setup", "Control", "HUD")
    val selectedTab = remember { mutableStateOf(0) }
    val baseUrl = remember { mutableStateOf("http://10.0.2.2:8000") }

    LaunchedEffect(baseUrl.value) {
        val work = PeriodicWorkRequestBuilder<ApprovalWorker>(15, TimeUnit.MINUTES)
            .setInputData(workDataOf("base_url" to baseUrl.value))
            .build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(
            "atlas-approval-poll",
            ExistingPeriodicWorkPolicy.UPDATE,
            work,
        )
    }

    Scaffold(
        topBar = {
            TabRow(selectedTabIndex = selectedTab.value) {
                tabs.forEachIndexed { index, title ->
                    Tab(
                        selected = selectedTab.value == index,
                        onClick = { selectedTab.value = index },
                        text = { Text(title) },
                    )
                }
            }
        },
    ) { padding ->
        Column(modifier = Modifier.padding(padding)) {
            when (selectedTab.value) {
                0 -> SetupTab(baseUrl, store)
                1 -> ControlTab(baseUrl.value, store)
                2 -> HudTab(baseUrl.value, store)
            }
        }
    }
}

@Composable
fun SetupTab(baseUrl: androidx.compose.runtime.MutableState<String>, store: TokenStore) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl.value) { AtlasApi(baseUrl.value) }
    val email = remember { mutableStateOf("") }
    val password = remember { mutableStateOf("") }
    val deviceName = remember { mutableStateOf("Atlas Remote") }

    val qrLauncher = rememberLauncherForActivityResult(ScanContract()) { result ->
        val contents = result.contents
        if (contents != null) {
            if (contents.startsWith("atlas-pair:")) {
                val pairingToken = contents.removePrefix("atlas-pair:").trim()
                scope.launch(Dispatchers.IO) {
                    val pairing = api.pairDevice(pairingToken)
                    if (pairing != null) {
                        store.deviceToken = pairing.deviceToken
                    }
                }
            } else {
                store.deviceToken = contents
            }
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

    Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Base URL", fontWeight = FontWeight.Bold)
        OutlinedTextField(
            value = baseUrl.value,
            onValueChange = { baseUrl.value = it },
            modifier = Modifier.fillMaxWidth(),
        )

        Text("Owner Login", fontWeight = FontWeight.Bold)
        OutlinedTextField(value = email.value, onValueChange = { email.value = it }, modifier = Modifier.fillMaxWidth(), label = { Text("Email") })
        OutlinedTextField(value = password.value, onValueChange = { password.value = it }, modifier = Modifier.fillMaxWidth(), label = { Text("Password") })
        Button(onClick = {
            scope.launch(Dispatchers.IO) {
                val token = api.login(email.value, password.value)
                if (token != null) {
                    store.accessToken = token
                }
            }
        }) {
            Text("Login")
        }

        Text("Device Token", fontWeight = FontWeight.Bold)
        OutlinedTextField(
            value = store.deviceToken ?: "",
            onValueChange = { store.deviceToken = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Paste device token or pairing code") },
        )
        Button(onClick = {
            permissionLauncher.launch(Manifest.permission.CAMERA)
        }) {
            Text("Scan QR")
        }
        Button(onClick = {
            val value = store.deviceToken ?: return@Button
            val pairingToken = value.removePrefix("atlas-pair:").trim()
            scope.launch(Dispatchers.IO) {
                val pairing = api.pairDevice(pairingToken)
                if (pairing != null) {
                    store.deviceToken = pairing.deviceToken
                }
            }
        }) {
            Text("Redeem Pairing Code")
        }
        Button(onClick = {
            val token = store.accessToken ?: return@Button
            scope.launch(Dispatchers.IO) {
                val result = api.registerDevice(token, deviceName.value)
                if (result != null) {
                    store.deviceToken = result.token
                }
            }
        }) {
            Text("Register Device (owner auth)")
        }
        OutlinedTextField(
            value = deviceName.value,
            onValueChange = { deviceName.value = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Device name") },
        )
    }
}

@Composable
fun ControlTab(baseUrl: String, store: TokenStore) {
    val context = LocalContext.current
    val activity = context as MainActivity
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { AtlasApi(baseUrl) }
    val input = remember { mutableStateOf("") }
    val transcript = remember { mutableStateOf("") }

    val speechLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val data = result.data
        val matches = data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
        val spoken = matches?.firstOrNull()
        if (spoken != null) {
            transcript.value = spoken
            input.value = spoken
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault())
                putExtra(RecognizerIntent.EXTRA_PROMPT, "Say: Atlas ...")
            }
            speechLauncher.launch(intent)
        }
    }

    Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Voice / Command", fontWeight = FontWeight.Bold)
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { permissionLauncher.launch(Manifest.permission.RECORD_AUDIO) }) {
                Text("Push to Talk")
            }
            Button(onClick = {
                val token = store.deviceToken ?: return@Button
                val accessToken = store.accessToken
                scope.launch(Dispatchers.IO) {
                    val task = api.sendCommand(token, input.value)
                    val report = if (task != null && accessToken != null) {
                        api.getTask(accessToken, task.id)?.report
                    } else null
                    activity.speak(report ?: "Command sent.")
                }
            }) {
                Text("Send")
            }
        }
        OutlinedTextField(
            value = input.value,
            onValueChange = { input.value = it },
            modifier = Modifier.fillMaxWidth(),
            label = { Text("Command text") },
        )
        if (transcript.value.isNotBlank()) {
            Text("Transcript: ${transcript.value}")
        }
        Spacer(modifier = Modifier.height(8.dp))
        Text("Wakeword: \"Atlas\" (push-to-talk)", fontWeight = FontWeight.Medium)
    }
}

@Composable
fun HudTab(baseUrl: String, store: TokenStore) {
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { AtlasApi(baseUrl) }
    val approvals = remember { mutableStateOf(listOf<ApprovalRequest>()) }
    val cards = remember { mutableStateOf(listOf<HudCard>()) }

    Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = {
                val token = store.accessToken ?: return@Button
                scope.launch(Dispatchers.IO) {
                    approvals.value = api.listApprovals(token)
                }
            }) {
                Text("Refresh Approvals")
            }
            Button(onClick = {
                val token = store.accessToken ?: return@Button
                scope.launch(Dispatchers.IO) {
                    cards.value = api.listHudCards(token)
                }
            }) {
                Text("Refresh HUD")
            }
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
                                api.approve(approval.id, store.deviceToken, store.accessToken)
                            }
                        }) { Text("Approve") }
                        Button(onClick = {
                            scope.launch(Dispatchers.IO) {
                                api.reject(approval.id, store.deviceToken, store.accessToken)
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
