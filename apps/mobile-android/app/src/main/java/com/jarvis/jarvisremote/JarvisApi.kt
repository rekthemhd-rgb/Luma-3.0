package com.jarvis.jarvisremote

import android.util.Log
import okhttp3.MultipartBody
import android.provider.OpenableColumns
import android.net.Uri
import android.content.Context
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.URI
import java.util.concurrent.TimeUnit

class JarvisApi(private val baseUrl: String) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(300, TimeUnit.SECONDS)
        .writeTimeout(300, TimeUnit.SECONDS)
        .callTimeout(300, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()
    private val healthClient = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(3, TimeUnit.SECONDS)
        .writeTimeout(3, TimeUnit.SECONDS)
        .callTimeout(3, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()
    private val json = Json { ignoreUnknownKeys = true }
    private val mediaType = "application/json".toMediaType()
    private val tag = "JarvisApi"
    private val normalizedBaseUrl = normalizeBaseUrl(baseUrl)
    @Volatile private var preferredBaseUrl = normalizedBaseUrl

    data class CommandResult(
        val response: AssistantResponse?,
        val statusCode: Int,
        val rawBody: String?,
    )

    @Serializable
    data class OAuthAccount(
        val provider: String,
    )

    data class ConnectorStartResult(
        val authUrl: String?,
        val statusCode: Int,
        val errorDetail: String?,
    )


    fun startPairingCode(deviceToken: String?): PairingStartResult {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/pairing/start")
            .post("{}".toRequestBody(mediaType))
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        return try {
            client.newCall(requestBuilder.build()).execute().use { response ->
                val body = response.body?.string()
                if (response.isSuccessful && body != null) {
                    val parsed = json.decodeFromString(PairingStartResponse.serializer(), body)
                    return PairingStartResult(parsed.pairingCode, parsed.expiresAt, response.code, null)
                }
                PairingStartResult(null, null, response.code, body)
            }
        } catch (ex: IOException) {
            Log.e(tag, "startPairingCode network error", ex)
            PairingStartResult(null, null, -1, "network_error")
        }
    }

    fun healthCheckNow(): Boolean = healthCheck(normalizedBaseUrl)

    fun whoamiDevice(deviceToken: String): WhoamiResult {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/whoami/device")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string()
                if (response.isSuccessful && body != null) {
                    val parsed = json.decodeFromString(WhoamiDeviceResponse.serializer(), body)
                    return WhoamiResult(parsed.deviceId, parsed.scopes, parsed.serverVersion, parsed.buildHash, response.code, null)
                }
                WhoamiResult(null, emptyList(), null, null, response.code, body)
            }
        } catch (ex: IOException) {
            Log.e(tag, "whoamiDevice network error", ex)
            WhoamiResult(null, emptyList(), null, null, -1, "network_error")
        }
    }

    fun eventsPing(deviceToken: String): PingResult {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/events")
            .addHeader("X-Device-Token", deviceToken)
            .addHeader("Accept", "text/event-stream")
            .get()
            .build()
        return try {
            healthClient.newCall(request).execute().use { response ->
                PingResult(response.isSuccessful, response.code, if (response.isSuccessful) null else response.body?.string())
            }
        } catch (ex: IOException) {
            Log.e(tag, "eventsPing network error", ex)
            PingResult(false, -1, "network_error")
        }
    }

    fun voicePing(deviceToken: String, language: String): PingResult {
        val payload = buildJsonObject {
            put("text", "ping")
            put("channel", "voice")
            put("push_to_talk", true)
            put("language", language)
            put("response_language", language)
        }.toString()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/assistant-device/command")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            healthClient.newCall(request).execute().use { response ->
                PingResult(response.isSuccessful, response.code, if (response.isSuccessful) null else response.body?.string())
            }
        } catch (ex: IOException) {
            Log.e(tag, "voicePing network error", ex)
            PingResult(false, -1, "network_error")
        }
    }
    fun registerDevice(pairingCode: String, name: String): DeviceRegisterResult {
        val payload = DeviceRegisterRequest(deviceType = "phone", name = name, pairingCode = pairingCode)
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/devices/register")
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string()
                if (!response.isSuccessful || body == null) {
                    return DeviceRegisterResult(null, response.code, body)
                }
                val parsed = try {
                    json.decodeFromString(DeviceRegisterResponse.serializer(), body)
                } catch (_: Exception) {
                    null
                }
                DeviceRegisterResult(parsed, response.code, if (parsed == null) body else null)
            }
        } catch (ex: IOException) {
            DeviceRegisterResult(null, -1, "network_error")
        }
    }

    fun completeDevicePairing(pairingToken: String): DevicePairingCompleteResult {
        val payload = DevicePairingRequest(pairingToken = pairingToken)
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/devices/pair/complete")
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string()
                if (!response.isSuccessful || body == null) {
                    return DevicePairingCompleteResult(null, response.code, body)
                }
                val parsed = try {
                    json.decodeFromString(DevicePairingResponse.serializer(), body)
                } catch (_: Exception) {
                    null
                }
                DevicePairingCompleteResult(parsed, response.code, if (parsed == null) body else null)
            }
        } catch (ex: IOException) {
            Log.e(tag, "completeDevicePairing network error", ex)
            DevicePairingCompleteResult(null, -1, "network_error")
        }
    }

    private fun healthCheck(url: String): Boolean {
        val request = Request.Builder()
            .url("${url}/health")
            .get()
            .build()
        return try {
            healthClient.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (ex: IOException) {
            Log.w(tag, "healthCheck failed", ex)
            false
        }
    }

    fun waitForHealth(maxWaitMs: Long = 5000L): Boolean {
        val deadline = System.currentTimeMillis() + maxWaitMs
        while (System.currentTimeMillis() < deadline) {
            for (candidate in candidateUrls()) {
                if (healthCheck(candidate)) {
                    preferredBaseUrl = candidate
                    return true
                }
            }
            try {
                Thread.sleep(750L)
            } catch (_: InterruptedException) {
                break
            }
        }
        return false
    }

    fun sendCommand(deviceToken: String, text: String, language: String): CommandResult {
        val payload = buildJsonObject {
            put("text", text)
            put("channel", "voice")
            put("push_to_talk", true)
            put("language", language)
            put("response_language", language)
        }.toString()
        val base = preferredBaseUrl
        Log.d(tag, "sendCommand request baseUrl=$base text=$text language=$language")
        val request = Request.Builder()
            .url("${base}/assistant-device/command")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string()
                Log.d(tag, "sendCommand response code=${response.code} body=${body ?: "<null>"}")
                if (!response.isSuccessful || body == null) {
                    return CommandResult(null, response.code, body)
                }
                val parsed = decodeAssistantResponse(body)
                CommandResult(parsed, response.code, body)
            }
        } catch (ex: IOException) {
            Log.e(tag, "sendCommand network error", ex)
            for (candidate in candidateUrls()) {
                if (candidate == base) continue
                try {
                    val retryRequest = Request.Builder()
                        .url("${candidate}/assistant-device/command")
                        .addHeader("X-Device-Token", deviceToken)
                        .post(payload.toRequestBody(mediaType))
                        .build()
                    client.newCall(retryRequest).execute().use { response ->
                        val body = response.body?.string()
                        Log.d(tag, "sendCommand retry code=${response.code} body=${body ?: "<null>"}")
                        if (!response.isSuccessful || body == null) {
                            return CommandResult(null, response.code, body)
                        }
                        val parsed = decodeAssistantResponse(body)
                        preferredBaseUrl = candidate
                        return CommandResult(parsed, response.code, body)
                    }
                } catch (retryEx: IOException) {
                    Log.e(tag, "sendCommand retry error", retryEx)
                }
            }
            val fallback = fallbackHttpUrl(base)
            if (fallback != null) {
                return try {
                    val retryRequest = Request.Builder()
                        .url("${fallback}/assistant-device/command")
                        .addHeader("X-Device-Token", deviceToken)
                        .post(payload.toRequestBody(mediaType))
                        .build()
                    client.newCall(retryRequest).execute().use { response ->
                        val body = response.body?.string()
                        Log.d(tag, "sendCommand retry code=${response.code} body=${body ?: "<null>"}")
                        if (!response.isSuccessful || body == null) {
                            return CommandResult(null, response.code, body)
                        }
                        val parsed = decodeAssistantResponse(body)
                        CommandResult(parsed, response.code, body)
                    }
                } catch (retryEx: IOException) {
                    Log.e(tag, "sendCommand retry error", retryEx)
                    CommandResult(null, -1, null)
                }
            }
            CommandResult(null, -1, null)
        }
    }

    private fun decodeAssistantResponse(body: String): AssistantResponse? {
        return try {
            val parsed = json.decodeFromString(AssistantResponse.serializer(), body)
            if (!parsed.text.isNullOrBlank()) {
                return parsed
            }
            val obj = json.parseToJsonElement(body).jsonObject
            val nestedText = obj["response"]?.jsonObject?.get("text")?.jsonPrimitive?.contentOrNull
            if (!nestedText.isNullOrBlank()) {
                val lang = obj["response"]?.jsonObject?.get("language")?.jsonPrimitive?.contentOrNull
                return AssistantResponse(text = nestedText, language = lang ?: parsed.language)
            }
            val reportMd = obj["report_md"]?.jsonPrimitive?.contentOrNull
            val reportText = extractSummaryText(reportMd)
            if (!reportText.isNullOrBlank()) {
                return AssistantResponse(text = reportText, language = parsed.language)
            }
            parsed
        } catch (ex: Exception) {
            Log.e(tag, "sendCommand decode failed", ex)
            null
        }
    }

    private fun extractSummaryText(reportMd: String?): String? {
        if (reportMd.isNullOrBlank()) return null
        val lines = reportMd.lines()
        val summaryHeader = lines.indexOfFirst { it.trim().equals("# Summary", ignoreCase = true) }
        val content = if (summaryHeader >= 0) lines.drop(summaryHeader + 1) else lines
        val textLines = mutableListOf<String>()
        for (line in content) {
            val trimmed = line.trim()
            if (trimmed.startsWith("#")) break
            if (trimmed.isBlank()) {
                if (textLines.isNotEmpty()) break
                continue
            }
            textLines.add(trimmed)
        }
        val joined = textLines.joinToString(" ").trim()
        return joined.ifBlank { null }
    }

    fun updateLocation(
        deviceToken: String,
        lat: Double,
        lon: Double,
        accuracy: Double?,
        source: String,
    ): Boolean {
        val payload = LocationUpdateRequest(lat = lat, lon = lon, accuracy = accuracy, source = source)
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/location/device/update")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string()
                Log.d(tag, "updateLocation response code=${response.code} body=${body ?: "<null>"}")
                response.isSuccessful
            }
        } catch (ex: IOException) {
            Log.e(tag, "updateLocation network error", ex)
            false
        }
    }

    fun getTask(deviceToken: String, taskId: Int): TaskResponse? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/tasks/$taskId")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            return json.decodeFromString(TaskResponse.serializer(), response.body?.string() ?: return null)
        }
    }


    fun listApprovals(deviceToken: String?): List<ApprovalRequest> {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/approvals/pending")
            .get()
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            return json.decodeFromString(ListSerializer(ApprovalRequest.serializer()), body)
        }
    }


    fun listConnectors(deviceToken: String?): List<OAuthAccount> {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/connectors")
            .get()
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            return json.decodeFromString(ListSerializer(OAuthAccount.serializer()), body)
        }
    }


    fun startConnector(deviceToken: String?, provider: String): ConnectorStartResult {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/connectors/$provider/start")
            .post("{}".toRequestBody(mediaType))
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        return try {
            client.newCall(requestBuilder.build()).execute().use { response ->
                val body = response.body?.string()
                if (response.isSuccessful && body != null) {
                    val authUrl = json.parseToJsonElement(body).jsonObject["auth_url"]?.jsonPrimitive?.content
                    return ConnectorStartResult(authUrl, response.code, null)
                }
                val detail = body?.let {
                    runCatching {
                        json.parseToJsonElement(it).jsonObject["detail"]?.jsonPrimitive?.content
                    }.getOrNull()
                }
                ConnectorStartResult(null, response.code, detail)
            }
        } catch (ex: IOException) {
            Log.e(tag, "startConnector network error", ex)
            ConnectorStartResult(null, -1, "network_error")
        }
    }


    fun approve(approvalId: Int, deviceToken: String?): Boolean {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/approvals/$approvalId/approve")
            .post("{}".toRequestBody(mediaType))
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            return response.isSuccessful
        }
    }


    fun reject(approvalId: Int, deviceToken: String?): Boolean {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/approvals/$approvalId/reject")
            .post("{}".toRequestBody(mediaType))
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            return response.isSuccessful
        }
    }



    fun listAttention(deviceToken: String): List<AttentionDecision> {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/attention/queue")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(AttentionDecision.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun ackAttention(deviceToken: String, decisionId: Int): Boolean {
        val payload = buildJsonObject { put("decision_id", decisionId) }.toString()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/attention/ack")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    fun snoozeAttention(deviceToken: String, decisionId: Int, minutes: Int = 30): Boolean {
        val payload = buildJsonObject {
            put("decision_id", decisionId)
            put("minutes", minutes)
        }.toString()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/attention/snooze")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    fun requestAttentionApproval(deviceToken: String, decisionId: Int): Boolean {
        val payload = buildJsonObject { put("decision_id", decisionId) }.toString()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/attention/request_approval")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    fun listHudCards(deviceToken: String?): List<HudCard> {
        val requestBuilder = Request.Builder()
            .url("${normalizedBaseUrl}/hud/cards?limit=20")
            .get()
        if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            return json.decodeFromString(ListSerializer(HudCard.serializer()), body)
        }
    }


    private fun normalizeBaseUrl(value: String): String {
        return value.trim().removeSuffix("/")
    }


    fun listInbox(deviceToken: String): List<EmailInboxItem> {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/email/inbox")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(EmailInboxItem.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun readThread(deviceToken: String, threadId: String): EmailThreadResponse? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/email/thread/$threadId")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(EmailThreadResponse.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }

    fun draftReply(deviceToken: String, threadId: String, stance: String): DraftReplyResponse? {
        val payload = DraftReplyRequest(threadId = threadId, stance = stance)
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/email/draft_reply")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(DraftReplyResponse.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }

    fun requestSendDraft(deviceToken: String, draftId: String): Boolean {
        val payload = SendDraftRequest(draftId = draftId)
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/email/send_draft")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    fun listCalendarToday(deviceToken: String): List<CalendarEventRead> {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/calendar/today")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(CalendarEventRead.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun createCalendarEvent(deviceToken: String, payload: CalendarEventCreate): CalendarEventRead? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/calendar/events")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(CalendarEventRead.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }

    fun proposeCalendarTimes(deviceToken: String, payload: CalendarProposeRequest): CalendarProposeResponse? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/calendar/propose_times")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(CalendarProposeResponse.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }

    fun listTravelSuggestions(deviceToken: String): String? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/calendar/travel_suggestions")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                response.body?.string()
            }
        } catch (_: IOException) {
            null
        }
    }

    fun hueDiscover(deviceToken: String): List<HueBridge> {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/smarthome/hue/discover")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(HueBridge.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun hueCreateUser(deviceToken: String, bridgeIp: String): String? {
        val payload = buildJsonObject { put("bridge_ip", bridgeIp) }.toString()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/smarthome/hue/create_user")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.parseToJsonElement(body).jsonObject["username"]?.jsonPrimitive?.content
            }
        } catch (_: IOException) {
            null
        }
    }

    fun hueSaveConfig(deviceToken: String, payload: HueConfigUpdate): Boolean {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/smarthome/hue/config")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    fun listHueLights(deviceToken: String): List<HueLight> {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/smarthome/hue/lights")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(HueLight.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun listHueScenes(deviceToken: String): List<HueScene> {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/smarthome/hue/scenes")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(HueScene.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun hueAction(deviceToken: String, payload: HueActionRequest): Boolean {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/smarthome/hue/action")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }


    fun getTradeConfig(deviceToken: String): TradeConfigRead? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/trading/config")
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(TradeConfigRead.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }

    fun updateTradeConfig(deviceToken: String, payload: TradeConfigUpdate): TradeConfigRead? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/trading/config")
            .addHeader("X-Device-Token", deviceToken)
            .patch(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(TradeConfigRead.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }

    fun confirmLiveTrading(deviceToken: String): Boolean {
        val payload = buildJsonObject { put("phrase", "enable live trading") }.toString()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/trading/live/confirm")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    fun runBacktest(deviceToken: String, payload: BacktestRequest): BacktestMetrics? {
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/trading/backtest")
            .addHeader("X-Device-Token", deviceToken)
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return null
                val body = response.body?.string() ?: return null
                json.decodeFromString(BacktestMetrics.serializer(), body)
            }
        } catch (_: IOException) {
            null
        }
    }


    

    fun listVaultAssets(deviceToken: String, inbox: Boolean = false): List<FileAssetRead> {
        val url = if (inbox) "${normalizedBaseUrl}/vault/assets?inbox=true" else "${normalizedBaseUrl}/vault/assets"
        val request = Request.Builder()
            .url(url)
            .addHeader("X-Device-Token", deviceToken)
            .get()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return emptyList()
                val body = response.body?.string() ?: return emptyList()
                json.decodeFromString(ListSerializer(FileAssetRead.serializer()), body)
            }
        } catch (_: IOException) {
            emptyList()
        }
    }

    fun uploadVaultFile(context: Context, deviceToken: String, uri: Uri): Boolean {
        val name = resolveDisplayName(context, uri) ?: "upload.bin"
        val type = context.contentResolver.getType(uri) ?: "application/octet-stream"
        val bytes = context.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return false
        val requestBody = bytes.toRequestBody(type.toMediaType())
        val multipart = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("file", name, requestBody)
            .build()
        val request = Request.Builder()
            .url("${normalizedBaseUrl}/vault/upload")
            .addHeader("X-Device-Token", deviceToken)
            .post(multipart)
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                response.isSuccessful
            }
        } catch (_: IOException) {
            false
        }
    }

    private fun resolveDisplayName(context: Context, uri: Uri): String? {
        val cursor = context.contentResolver.query(uri, null, null, null, null) ?: return null
        cursor.use {
            val nameIndex = it.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (it.moveToFirst() && nameIndex >= 0) {
                return it.getString(nameIndex)
            }
        }
        return null
    }
private fun candidateUrls(): List<String> {
        val urls = mutableListOf<String>()
        fun add(value: String?) {
            if (!value.isNullOrBlank() && !urls.contains(value)) {
                urls.add(value)
            }
        }
        add(preferredBaseUrl)
        add(normalizedBaseUrl)
        add(fallbackHttpUrl(preferredBaseUrl))
        add(fallbackHttpUrl(normalizedBaseUrl))
        add(fallbackHttpsUrl(preferredBaseUrl))
        add(fallbackHttpsUrl(normalizedBaseUrl))
        return urls
    }

    private fun fallbackHttpsUrl(value: String): String? {
        val trimmed = value.trim()
        return if (trimmed.startsWith("http://")) {
            "https://${trimmed.removePrefix("http://")}" 
        } else null
    }

    private fun fallbackHttpUrl(value: String): String? {
        val trimmed = value.trim()
        return if (trimmed.startsWith("https://")) {
            "http://${trimmed.removePrefix("https://")}"
        } else null
    }
}












