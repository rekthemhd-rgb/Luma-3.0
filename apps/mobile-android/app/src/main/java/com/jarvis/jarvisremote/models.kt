package com.jarvis.jarvisremote

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

@Serializable
data class ApprovalRequest(
    val id: Int,
    @SerialName("action_type") val actionType: String,
    @SerialName("summary_md") val summary: String,
    val status: String,
    @SerialName("risk_label") val riskLabel: String? = null,
    val payload: JsonElement? = null,
    @SerialName("rollback_hint") val rollbackHint: String? = null,
)

@Serializable
data class AttentionAction(
    val type: String,
    val label: String? = null,
    val target: String? = null,
    val payload: JsonObject? = null,
)

@Serializable
data class AttentionDecision(
    val id: Int,
    @SerialName("decision_type") val decisionType: String,
    val channel: String,
    val message: String,
    val reason: String,
    @SerialName("urgency_score") val urgencyScore: Int,
    @SerialName("requires_ack") val requiresAck: Boolean,
    val status: String,
    @SerialName("created_at") val createdAt: String,
    @SerialName("acknowledged_at") val acknowledgedAt: String? = null,
    val payload: JsonObject? = null,
    val actions: List<AttentionAction> = emptyList(),
    @SerialName("snoozed_until") val snoozedUntil: String? = null,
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
data class AssistantResponse(
    val text: String? = null,
    val language: String? = null,
)

@Serializable
data class DeviceRegisterRequest(
    @SerialName("device_type") val deviceType: String,
    val name: String,
    @SerialName("pairing_code") val pairingCode: String,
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

@Serializable
data class DevicePairingStartRequest(
    @SerialName("device_token") val deviceToken: String,
)

@Serializable
data class DevicePairingStartResponse(
    @SerialName("pairing_token") val pairingToken: String,
    @SerialName("short_code") val shortCode: String,
    @SerialName("qr_payload") val qrPayload: String,
    @SerialName("expires_at") val expiresAt: String,
)

@Serializable
data class LocationUpdateRequest(
    val lat: Double,
    val lon: Double,
    val accuracy: Double? = null,
    val source: String,
)

@Serializable
data class LocationUpdateResponse(
    val lat: Double,
    val lon: Double,
    val accuracy: Double? = null,
    val source: String,
    @SerialName("updated_at") val updatedAt: String,
)


@Serializable
data class PairingStartResponse(
    @SerialName("pairing_code") val pairingCode: String,
    @SerialName("expires_at") val expiresAt: String,
)

@Serializable
data class WhoamiDeviceResponse(
    @SerialName("device_id") val deviceId: Int,
    val scopes: List<String> = emptyList(),
    @SerialName("server_version") val serverVersion: String? = null,
    @SerialName("build_hash") val buildHash: String? = null,
)

data class PairingStartResult(
    val pairingCode: String?,
    val expiresAt: String?,
    val statusCode: Int,
    val errorDetail: String?,
)

data class WhoamiResult(
    val deviceId: Int?,
    val scopes: List<String> = emptyList(),
    val serverVersion: String?,
    val buildHash: String?,
    val statusCode: Int,
    val errorDetail: String?,
)

data class PingResult(
    val ok: Boolean,
    val statusCode: Int,
    val errorDetail: String?,
)
@Serializable
data class EmailInboxItem(
    @SerialName("thread_id") val threadId: String,
    val subject: String,
    @SerialName("from_email") val fromEmail: String,
    val snippet: String,
    @SerialName("received_at") val receivedAt: String? = null,
)

@Serializable
data class EmailThreadMessage(
    val id: String,
    @SerialName("thread_id") val threadId: String,
    val subject: String,
    val snippet: String,
    @SerialName("from_email") val fromEmail: String,
    val to: List<String> = emptyList(),
    @SerialName("received_at") val receivedAt: String? = null,
)

@Serializable
data class EmailThreadResponse(
    @SerialName("thread_id") val threadId: String,
    val messages: List<EmailThreadMessage> = emptyList(),
)

@Serializable
data class DraftReplyRequest(
    @SerialName("thread_id") val threadId: String,
    val stance: String,
    val constraints: String? = null,
)

@Serializable
data class DraftReplyOption(
    @SerialName("draft_id") val draftId: String,
    val subject: String,
    val body: String,
    val tone: String,
)

@Serializable
data class DraftReplyResponse(
    val options: List<DraftReplyOption> = emptyList(),
)

@Serializable
data class SendDraftRequest(
    @SerialName("draft_id") val draftId: String,
)

@Serializable
data class CalendarEventRead(
    val id: String,
    val title: String,
    val start: String,
    val end: String,
    val location: String? = null,
    val attendees: List<String> = emptyList(),
)

@Serializable
data class CalendarEventCreate(
    val title: String,
    val start: String,
    val end: String,
    val location: String? = null,
    val attendees: List<String> = emptyList(),
)

@Serializable
data class CalendarProposeRequest(
    @SerialName("time_from") val timeFrom: String,
    @SerialName("time_to") val timeTo: String,
    @SerialName("duration_minutes") val durationMinutes: Int,
    val preference: String = "balance",
    @SerialName("max_options") val maxOptions: Int = 3,
)

@Serializable
data class CalendarProposeOption(
    val label: String,
    val start: String,
    val end: String,
)

@Serializable
data class CalendarProposeResponse(
    val options: List<CalendarProposeOption> = emptyList(),
)

@Serializable
data class HueBridge(
    val id: String? = null,
    val ip: String,
)

@Serializable
data class HueConfigUpdate(
    @SerialName("bridge_ip") val bridgeIp: String,
    val username: String,
)

@Serializable
data class HueLight(
    val id: String,
    val name: String,
    @SerialName("is_on") val isOn: Boolean,
    val brightness: Int? = null,
)

@Serializable
data class HueScene(
    val id: String,
    val name: String,
)

@Serializable
data class HueActionRequest(
    @SerialName("light_id") val lightId: String? = null,
    @SerialName("scene_id") val sceneId: String? = null,
    val on: Boolean? = null,
)


@Serializable
data class TradeConfigRead(
    @SerialName("max_position_size") val maxPositionSize: Double,
    @SerialName("max_daily_loss") val maxDailyLoss: Double,
    @SerialName("max_trades_per_day") val maxTradesPerDay: Int,
    @SerialName("instrument_whitelist") val instrumentWhitelist: List<String>? = null,
    @SerialName("paper_trading_enabled") val paperTradingEnabled: Boolean,
    @SerialName("trading_mode") val tradingMode: String,
    @SerialName("live_toggle") val liveToggle: Boolean,
    @SerialName("live_enabled") val liveEnabled: Boolean,
    @SerialName("live_confirmed_at") val liveConfirmedAt: String? = null,
)

@Serializable
data class TradeConfigUpdate(
    @SerialName("trading_mode") val tradingMode: String? = null,
    @SerialName("live_toggle") val liveToggle: Boolean? = null,
)

@Serializable
data class BacktestRequest(
    val instrument: String,
    @SerialName("strategy_id") val strategyId: Int? = null,
    @SerialName("strategy_type") val strategyType: String? = null,
    @SerialName("lookback_days") val lookbackDays: Int? = 90,
)

@Serializable
data class BacktestMetrics(
    val instrument: String,
    val strategy: String,
    val trades: Int,
    @SerialName("win_rate") val winRate: Double,
    @SerialName("total_return") val totalReturn: Double,
    @SerialName("average_return") val averageReturn: Double,
    @SerialName("max_drawdown") val maxDrawdown: Double,
)





@Serializable
data class FileAssetRead(
    val id: Int,
    @SerialName("original_path") val originalPath: String,
    val mime: String,
    val size: Int,
    @SerialName("created_at") val createdAt: String,
)

@Serializable
data class VaultSearchResult(
    @SerialName("asset_id") val assetId: Int,
    val snippet: String,
)

@Serializable
data class VaultSearchResponse(
    val results: List<VaultSearchResult> = emptyList(),
)


data class DeviceRegisterResult(
    val response: DeviceRegisterResponse?,
    val statusCode: Int,
    val errorDetail: String? = null,
)

data class DevicePairingCompleteResult(
    val response: DevicePairingResponse?,
    val statusCode: Int,
    val errorDetail: String? = null,
)
