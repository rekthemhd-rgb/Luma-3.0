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
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
fun IntegrationsTab(baseUrl: String, store: TokenStore) {
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val deviceToken = store.deviceToken

    val inboxItems = remember { mutableStateOf(listOf<EmailInboxItem>()) }
    val threadMessages = remember { mutableStateOf(listOf<EmailThreadMessage>()) }
    val selectedThreadId = remember { mutableStateOf<String?>(null) }
    val stance = remember { mutableStateOf("") }
    val draftOptions = remember { mutableStateOf(listOf<DraftReplyOption>()) }
    val emailStatus = remember { mutableStateOf<String?>(null) }

    val calendarEvents = remember { mutableStateOf(listOf<CalendarEventRead>()) }
    val eventTitle = remember { mutableStateOf("") }
    val eventStart = remember { mutableStateOf("") }
    val eventEnd = remember { mutableStateOf("") }
    val eventLocation = remember { mutableStateOf("") }
    val eventAttendees = remember { mutableStateOf("") }
    val proposeFrom = remember { mutableStateOf("") }
    val proposeTo = remember { mutableStateOf("") }
    val proposeDuration = remember { mutableStateOf("30") }
    val proposeOptions = remember { mutableStateOf(listOf<CalendarProposeOption>()) }
    val travelSuggestions = remember { mutableStateOf<String?>(null) }

    val hueBridges = remember { mutableStateOf(listOf<HueBridge>()) }
    val hueBridgeIp = remember { mutableStateOf("") }
    val hueUsername = remember { mutableStateOf("") }
    val hueLights = remember { mutableStateOf(listOf<HueLight>()) }
    val hueScenes = remember { mutableStateOf(listOf<HueScene>()) }
    val hueStatus = remember { mutableStateOf<String?>(null) }

    Column(
        modifier = Modifier
            .padding(16.dp)
            .verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("Integrations", style = MaterialTheme.typography.titleMedium)

        HudPanel(title = "Gmail") {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            val items = api.listInbox(deviceToken)
                            withContext(Dispatchers.Main) {
                                inboxItems.value = items
                                emailStatus.value = "Inbox geladen"
                            }
                        }
                    }) { Text("Inbox laden") }
                }
                if (inboxItems.value.isNotEmpty()) {
                    inboxItems.value.take(5).forEach { item ->
                        Button(onClick = {
                            if (deviceToken == null) return@Button
                            scope.launch(Dispatchers.IO) {
                                val thread = api.readThread(deviceToken, item.threadId)
                                withContext(Dispatchers.Main) {
                                    selectedThreadId.value = item.threadId
                                    threadMessages.value = thread?.messages ?: emptyList()
                                }
                            }
                        }) {
                            Text("${item.subject} - ${item.fromEmail}")
                        }
                    }
                }
                if (selectedThreadId.value != null) {
                    Text("Thread ${selectedThreadId.value}", fontWeight = FontWeight.SemiBold)
                    threadMessages.value.forEach { msg ->
                        Text("${msg.fromEmail}: ${msg.snippet}")
                    }
                    OutlinedTextField(
                        value = stance.value,
                        onValueChange = { stance.value = it },
                        modifier = Modifier.fillMaxWidth(),
                        label = { Text("Antwort-Stance") },
                    )
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        val threadId = selectedThreadId.value ?: return@Button
                        val stanceText = stance.value.ifBlank { "Kurz beantworten." }
                        scope.launch(Dispatchers.IO) {
                            val response = api.draftReply(deviceToken, threadId, stanceText)
                            withContext(Dispatchers.Main) {
                                draftOptions.value = response?.options ?: emptyList()
                                emailStatus.value = "Draft erstellt"
                            }
                        }
                    }) { Text("Draft Reply") }
                    draftOptions.value.forEach { option ->
                        HudPanel(title = option.tone) {
                            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(option.subject, fontWeight = FontWeight.SemiBold)
                                Text(option.body)
                                Button(onClick = {
                                    if (deviceToken == null) return@Button
                                    scope.launch(Dispatchers.IO) {
                                        val ok = api.requestSendDraft(deviceToken, option.draftId)
                                        withContext(Dispatchers.Main) {
                                            emailStatus.value = if (ok) "Freigabe angefordert" else "Freigabe fehlgeschlagen"
                                        }
                                    }
                                }) { Text("Senden (Freigabe)") }
                            }
                        }
                    }
                }
                if (emailStatus.value != null) {
                    Text(emailStatus.value!!, color = MaterialTheme.colorScheme.secondary)
                }
            }
        }

        HudPanel(title = "Calendar") {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            val events = api.listCalendarToday(deviceToken)
                            withContext(Dispatchers.Main) {
                                calendarEvents.value = events
                            }
                        }
                    }) { Text("Heute laden") }
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            val suggestions = api.listTravelSuggestions(deviceToken)
                            withContext(Dispatchers.Main) {
                                travelSuggestions.value = suggestions
                            }
                        }
                    }) { Text("Travel Tipps") }
                }
                calendarEvents.value.forEach { event ->
                    Text("${event.title} @ ${event.start}")
                }
                if (travelSuggestions.value != null) {
                    Text(travelSuggestions.value!!)
                }
                Text("Event erstellen", fontWeight = FontWeight.SemiBold)
                OutlinedTextField(value = eventTitle.value, onValueChange = { eventTitle.value = it }, label = { Text("Titel") })
                OutlinedTextField(value = eventStart.value, onValueChange = { eventStart.value = it }, label = { Text("Start (ISO)") })
                OutlinedTextField(value = eventEnd.value, onValueChange = { eventEnd.value = it }, label = { Text("Ende (ISO)") })
                OutlinedTextField(value = eventLocation.value, onValueChange = { eventLocation.value = it }, label = { Text("Ort") })
                OutlinedTextField(value = eventAttendees.value, onValueChange = { eventAttendees.value = it }, label = { Text("Attendees (comma)") })
                Button(onClick = {
                    if (deviceToken == null) return@Button
                    val attendees = eventAttendees.value.split(",").map { it.trim() }.filter { it.isNotEmpty() }
                    val payload = CalendarEventCreate(
                        title = eventTitle.value,
                        start = eventStart.value,
                        end = eventEnd.value,
                        location = eventLocation.value.ifBlank { null },
                        attendees = attendees,
                    )
                    scope.launch(Dispatchers.IO) {
                        api.createCalendarEvent(deviceToken, payload)
                        val events = api.listCalendarToday(deviceToken)
                        withContext(Dispatchers.Main) {
                            calendarEvents.value = events
                        }
                    }
                }) { Text("Event speichern") }

                Text("Zeitvorschlaege", fontWeight = FontWeight.SemiBold)
                OutlinedTextField(value = proposeFrom.value, onValueChange = { proposeFrom.value = it }, label = { Text("Von (ISO)") })
                OutlinedTextField(value = proposeTo.value, onValueChange = { proposeTo.value = it }, label = { Text("Bis (ISO)") })
                OutlinedTextField(value = proposeDuration.value, onValueChange = { proposeDuration.value = it }, label = { Text("Dauer Minuten") })
                Button(onClick = {
                    if (deviceToken == null) return@Button
                    val duration = proposeDuration.value.toIntOrNull() ?: 30
                    val payload = CalendarProposeRequest(
                        timeFrom = proposeFrom.value,
                        timeTo = proposeTo.value,
                        durationMinutes = duration,
                    )
                    scope.launch(Dispatchers.IO) {
                        val response = api.proposeCalendarTimes(deviceToken, payload)
                        withContext(Dispatchers.Main) {
                            proposeOptions.value = response?.options ?: emptyList()
                        }
                    }
                }) { Text("Vorschlaege laden") }
                proposeOptions.value.forEach { option ->
                    Text("${option.label}: ${option.start} - ${option.end}")
                }
            }
        }

        HudPanel(title = "SmartHome (Hue)") {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            val bridges = api.hueDiscover(deviceToken)
                            withContext(Dispatchers.Main) {
                                hueBridges.value = bridges
                            }
                        }
                    }) { Text("Hue Discover") }
                }
                hueBridges.value.forEach { bridge ->
                    Button(onClick = { hueBridgeIp.value = bridge.ip }) { Text("Bridge ${bridge.ip}") }
                }
                OutlinedTextField(value = hueBridgeIp.value, onValueChange = { hueBridgeIp.value = it }, label = { Text("Bridge IP") })
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            val username = api.hueCreateUser(deviceToken, hueBridgeIp.value)
                            withContext(Dispatchers.Main) {
                                if (username != null) {
                                    hueUsername.value = username
                                    hueStatus.value = "Hue user erstellt"
                                } else {
                                    hueStatus.value = "Hue user fehlgeschlagen"
                                }
                            }
                        }
                    }) { Text("User erstellen") }
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        val payload = HueConfigUpdate(bridgeIp = hueBridgeIp.value, username = hueUsername.value)
                        scope.launch(Dispatchers.IO) {
                            val ok = api.hueSaveConfig(deviceToken, payload)
                            withContext(Dispatchers.Main) {
                                hueStatus.value = if (ok) "Hue gespeichert" else "Hue speichern fehlgeschlagen"
                            }
                        }
                    }) { Text("Config speichern") }
                }
                OutlinedTextField(value = hueUsername.value, onValueChange = { hueUsername.value = it }, label = { Text("Hue Username") })
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            val lights = api.listHueLights(deviceToken)
                            val scenes = api.listHueScenes(deviceToken)
                            withContext(Dispatchers.Main) {
                                hueLights.value = lights
                                hueScenes.value = scenes
                            }
                        }
                    }) { Text("Lights + Scenes") }
                }
                hueLights.value.forEach { light ->
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(light.name)
                        Button(onClick = {
                            if (deviceToken == null) return@Button
                            scope.launch(Dispatchers.IO) {
                                api.hueAction(deviceToken, HueActionRequest(lightId = light.id, on = !light.isOn))
                            }
                        }) { Text(if (light.isOn) "Off" else "On") }
                    }
                }
                hueScenes.value.forEach { scene ->
                    Button(onClick = {
                        if (deviceToken == null) return@Button
                        scope.launch(Dispatchers.IO) {
                            api.hueAction(deviceToken, HueActionRequest(sceneId = scene.id))
                        }
                    }) { Text("Scene: ${scene.name}") }
                }
                if (hueStatus.value != null) {
                    Text(hueStatus.value!!, color = MaterialTheme.colorScheme.secondary)
                }
            }
        }

        Spacer(modifier = Modifier.height(20.dp))
    }
}
