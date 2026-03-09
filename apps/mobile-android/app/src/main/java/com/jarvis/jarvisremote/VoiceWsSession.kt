package com.jarvis.jarvisremote

import android.util.Base64
import android.util.Log
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class VoiceWsSession(
    private val voiceUrl: String,
    private val deviceToken: String,
    private val onReady: () -> Unit,
    private val onState: (String) -> Unit,
    private val onTranscript: (String, Boolean, String?) -> Unit,
    private val onAssistantText: (String, String?) -> Unit,
    private val onAudioPolicy: (String) -> Unit = {},
    private val onEnd: () -> Unit,
) {
    private val tag = "VoiceWsSession"
    private val client = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.SECONDS)
        .writeTimeout(0, TimeUnit.SECONDS)
        .build()
    private val running = AtomicBoolean(false)
    private var webSocket: WebSocket? = null
    private val wsReady = AtomicBoolean(false)
    private val clientSessionId = UUID.randomUUID().toString()
    private var audioFramesSent = 0

    fun isReady(): Boolean = wsReady.get()

    fun start() {
        if (!running.compareAndSet(false, true)) return
        DebugLog.add(tag, "start() voiceUrl=$voiceUrl")
        Log.i(tag, "start() voiceUrl=$voiceUrl")
        openSocket()
    }

    fun cancel() {
        sendJson(JSONObject().apply {
            put("v", 1)
            put("type", "CANCEL")
        })
        stop()
    }

    fun stop() {
        running.set(false)
        wsReady.set(false)
        DebugLog.add(tag, "stop()")
        Log.i(tag, "stop()")
        webSocket?.close(1000, "done")
        webSocket = null
        onEnd()
    }

    fun sendAudioFrame(data: ByteArray, sampleRate: Int, channels: Int) {
        if (!wsReady.get()) return
        val frameMs = ((data.size / 2.0) / sampleRate * 1000.0).toInt()
        val payload = JSONObject().apply {
            put("v", 1)
            put("type", "AUDIO_FRAME")
            put("audio_format", "pcm_s16le")
            put("sample_rate_hz", sampleRate)
            put("channels", channels)
            put("frame_ms", frameMs)
            put("data_base64", Base64.encodeToString(data, Base64.NO_WRAP))
        }
        sendJson(payload)
        audioFramesSent += 1
        if (audioFramesSent % 50 == 0) {
            Log.i(tag, "Audio frames sent=$audioFramesSent frameMs=$frameMs")
            DebugLog.add(tag, "Audio frames sent=$audioFramesSent frameMs=$frameMs")
        }
    }

    fun notifyLocalTtsStart() {
        sendJson(JSONObject().apply {
            put("v", 1)
            put("type", "CLIENT_TTS_START")
        })
    }

    fun notifyLocalTtsEnd() {
        sendJson(JSONObject().apply {
            put("v", 1)
            put("type", "CLIENT_TTS_END")
        })
    }

    fun sendCommand(text: String, language: String? = null) {
        if (!wsReady.get()) return
        val payload = JSONObject().apply {
            put("v", 1)
            put("type", "COMMAND")
            put("text", text)
            if (!language.isNullOrBlank()) {
                put("language", language)
            }
        }
        sendJson(payload)
        DebugLog.add(tag, "COMMAND ${text.take(80)}")
        Log.i(tag, "COMMAND ${text.take(80)}")
    }

    private fun openSocket() {
        val request = Request.Builder().url(voiceUrl).build()
        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                wsReady.set(true)
                DebugLog.add(tag, "WS open")
                Log.i(tag, "WS open")
                val wake = JSONObject().apply {
                    put("v", 1)
                    put("type", "WAKE")
                    put("text", "Jarvis")
                    put("device_token", deviceToken)
                    put("session_id", clientSessionId)
                    put("client_session_id", clientSessionId)
                }
                sendJson(wake)
                onReady()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val payload = JSONObject(text)
                    when (payload.optString("type")) {
                        "STATE_UPDATE" -> {
                            val state = payload.optString("state")
                            if (state.isNotBlank()) {
                                onState(state)
                                DebugLog.add(tag, "STATE_UPDATE $state")
                                Log.i(tag, "STATE_UPDATE $state")
                            }
                        }
                        "PARTIAL_TRANSCRIPT", "FINAL_TRANSCRIPT" -> {
                            val transcript = payload.optString("text")
                            if (transcript.isNotBlank()) {
                                DebugLog.add(tag, "${payload.optString("type")} ${transcript.take(80)}")
                                val isFinal = payload.optString("type") == "FINAL_TRANSCRIPT"
                                onTranscript(transcript, isFinal, payload.optString("language"))
                            }
                        }
                        "ASSISTANT_TEXT" -> {
                            val assistant = payload.optString("text")
                            if (assistant.isNotBlank()) {
                                DebugLog.add(tag, "ASSISTANT_TEXT ${assistant.take(80)}")
                                Log.i(tag, "ASSISTANT_TEXT ${assistant.take(80)}")
                                onAssistantText(assistant, payload.optString("language"))
                            }
                        }
                        "TTS_AUDIO_FRAME" -> {
                            val textPayload = payload.optString("text")
                            if (textPayload.isNotBlank()) {
                                onAssistantText(textPayload, payload.optString("language"))
                            }
                        }
                        "AUDIO_POLICY" -> {
                            val policy = payload.optString("policy")
                            if (policy.isNotBlank()) {
                                DebugLog.add(tag, "AUDIO_POLICY $policy")
                                Log.i(tag, "AUDIO_POLICY $policy")
                                onAudioPolicy(policy)
                            }
                        }
                        "END" -> {
                            DebugLog.add(tag, "END")
                            Log.i(tag, "END")
                            stop()
                        }
                    }
                } catch (ex: Exception) {
                    Log.w(tag, "WS parse error", ex)
                    DebugLog.add(tag, "WS parse error: ${ex.message}")
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(tag, "WS failure", t)
                DebugLog.add(tag, "WS failure: ${t.message}")
                stop()
            }
        })
    }

    private fun sendJson(payload: JSONObject) {
        webSocket?.send(payload.toString())
    }
}
