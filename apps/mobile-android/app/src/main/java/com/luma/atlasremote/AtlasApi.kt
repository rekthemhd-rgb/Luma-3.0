package com.luma.atlasremote

import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

class AtlasApi(private val baseUrl: String) {
    private val client = OkHttpClient()
    private val json = Json { ignoreUnknownKeys = true }
    private val mediaType = "application/json".toMediaType()

    fun login(email: String, password: String): String? {
        val body = "username=$email&password=$password"
        val request = Request.Builder()
            .url("$baseUrl/auth/login")
            .post(body.toRequestBody("application/x-www-form-urlencoded".toMediaType()))
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            val payload = response.body?.string() ?: return null
            return json.parseToJsonElement(payload).jsonObject["access_token"]?.jsonPrimitive?.content
        }
    }

    fun registerDevice(accessToken: String, name: String): DeviceRegisterResponse? {
        val payload = DeviceRegisterRequest(deviceType = "phone", name = name)
        val request = Request.Builder()
            .url("$baseUrl/devices/register")
            .addHeader("Authorization", "Bearer $accessToken")
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            return json.decodeFromString(DeviceRegisterResponse.serializer(), response.body?.string() ?: return null)
        }
    }

    fun pairDevice(pairingToken: String): DevicePairingResponse? {
        val payload = DevicePairingRequest(pairingToken = pairingToken)
        val request = Request.Builder()
            .url("$baseUrl/devices/pair/complete")
            .post(json.encodeToString(payload).toRequestBody(mediaType))
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            return json.decodeFromString(DevicePairingResponse.serializer(), response.body?.string() ?: return null)
        }
    }

    fun sendCommand(deviceToken: String, text: String): TaskResponse? {
        val payload = json.encodeToString(
            mapOf(
                "text" to text,
                "channel" to "voice",
                "push_to_talk" to true,
            )
        )
        val request = Request.Builder()
            .url("$baseUrl/assistant/command")
            .addHeader("X-Device-Token", deviceToken)
            .post(payload.toRequestBody(mediaType))
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            return json.decodeFromString(TaskResponse.serializer(), response.body?.string() ?: return null)
        }
    }

    fun getTask(accessToken: String, taskId: Int): TaskResponse? {
        val request = Request.Builder()
            .url("$baseUrl/tasks/$taskId")
            .addHeader("Authorization", "Bearer $accessToken")
            .get()
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            return json.decodeFromString(TaskResponse.serializer(), response.body?.string() ?: return null)
        }
    }

    fun listApprovals(accessToken: String): List<ApprovalRequest> {
        val request = Request.Builder()
            .url("$baseUrl/approvals/pending")
            .addHeader("Authorization", "Bearer $accessToken")
            .get()
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            return json.decodeFromString(ListSerializer(ApprovalRequest.serializer()), body)
        }
    }

    fun approve(approvalId: Int, deviceToken: String?, accessToken: String?): Boolean {
        val requestBuilder = Request.Builder()
            .url("$baseUrl/approvals/$approvalId/approve")
            .post("{}".toRequestBody(mediaType))
        if (accessToken != null) {
            requestBuilder.addHeader("Authorization", "Bearer $accessToken")
        } else if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            return response.isSuccessful
        }
    }

    fun reject(approvalId: Int, deviceToken: String?, accessToken: String?): Boolean {
        val requestBuilder = Request.Builder()
            .url("$baseUrl/approvals/$approvalId/reject")
            .post("{}".toRequestBody(mediaType))
        if (accessToken != null) {
            requestBuilder.addHeader("Authorization", "Bearer $accessToken")
        } else if (deviceToken != null) {
            requestBuilder.addHeader("X-Device-Token", deviceToken)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            return response.isSuccessful
        }
    }

    fun listHudCards(accessToken: String): List<HudCard> {
        val request = Request.Builder()
            .url("$baseUrl/hud/cards?limit=20")
            .addHeader("Authorization", "Bearer $accessToken")
            .get()
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            return json.decodeFromString(ListSerializer(HudCard.serializer()), body)
        }
    }
}
