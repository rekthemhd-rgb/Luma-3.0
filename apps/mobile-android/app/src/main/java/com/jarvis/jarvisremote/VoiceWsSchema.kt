package com.jarvis.jarvisremote

object VoiceWsSchema {
    fun validateServerPayload(payload: Map<String, Any?>): Boolean {
        if (!payload.containsKey("v") || !payload.containsKey("type")) return false
        val type = payload["type"] as? String ?: return false
        return when (type) {
            "STATE_UPDATE", "PARTIAL_TRANSCRIPT", "FINAL_TRANSCRIPT", "ASSISTANT_TEXT" -> payload.containsKey("ts") || payload.containsKey("text")
            "AUDIO_POLICY" -> payload.containsKey("policy")
            "TTS_AUDIO_FRAME", "END" -> true
            else -> true
        }
    }

    fun validateClientPayload(payload: Map<String, Any?>): Boolean {
        if (!payload.containsKey("v") || !payload.containsKey("type")) return false
        val type = payload["type"] as? String ?: return false
        return when (type) {
            "AUDIO_FRAME" -> payload.containsKey("data_base64")
            "WAKE", "CANCEL", "CLIENT_TTS_START", "CLIENT_TTS_END" -> true
            else -> true
        }
    }
}
