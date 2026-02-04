package com.luma.atlasremote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class ApprovalRequest(
    val id: Int,
    @SerialName("action_type") val actionType: String,
    @SerialName("summary_md") val summary: String,
    val status: String,
)

@Serializable
data class HudCard(
    val id: Int,
    @SerialName("card_type") val cardType: String,
    @SerialName("payload_json") val payload: Map<String, String> = emptyMap(),
    val priority: Int,
    val status: String,
)

@Serializable
data class TaskResponse(
    val id: Int,
    @SerialName("report_md") val report: String? = null,
)

@Serializable
data class DeviceRegisterRequest(
    @SerialName("device_type") val deviceType: String,
    val name: String,
)

@Serializable
data class DeviceRegisterResponse(
    val token: String,
    val scopes: List<String>,
)

@Serializable
data class DevicePairingRequest(
    @SerialName("pairing_token") val pairingToken: String,
)

@Serializable
data class DevicePairingResponse(
    @SerialName("device_token") val deviceToken: String,
    val scopes: List<String>,
)
