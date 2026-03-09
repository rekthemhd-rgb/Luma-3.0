package com.jarvis.jarvisremote

import android.content.Context
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

class TokenStore(context: Context) {
    private val masterKey = MasterKey.Builder(context)
        .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
        .build()

    private val prefs = EncryptedSharedPreferences.create(
        context,
        "jarvis_remote_tokens",
        masterKey,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )

    var deviceToken: String?
        get() = prefs.getString(KEY_DEVICE_TOKEN, null)
        set(value) = prefs.edit().putString(KEY_DEVICE_TOKEN, value).apply()

    var baseUrl: String?
        get() = prefs.getString(KEY_BASE_URL, null)
        set(value) = prefs.edit().putString(KEY_BASE_URL, value).apply()

    var voiceUrl: String?
        get() = prefs.getString(KEY_VOICE_URL, null)
        set(value) = prefs.edit().putString(KEY_VOICE_URL, value).apply()

    var ttsVoiceName: String?
        get() = prefs.getString(KEY_TTS_VOICE_NAME, null)
        set(value) = prefs.edit().putString(KEY_TTS_VOICE_NAME, value).apply()

    var ttsSpeechRate: Float?
        get() {
            val stored = prefs.getFloat(KEY_TTS_SPEECH_RATE, -1f)
            return if (stored > 0f) stored else null
        }
        set(value) {
            if (value == null) {
                prefs.edit().remove(KEY_TTS_SPEECH_RATE).apply()
            } else {
                prefs.edit().putFloat(KEY_TTS_SPEECH_RATE, value).apply()
            }
        }

    var responseLanguage: String?
        get() = prefs.getString(KEY_RESPONSE_LANGUAGE, null)
        set(value) = prefs.edit().putString(KEY_RESPONSE_LANGUAGE, value).apply()

    var bluetoothHeadsetMode: Boolean
        get() = prefs.getBoolean(KEY_BLUETOOTH_HEADSET_MODE, false)
        set(value) = prefs.edit().putBoolean(KEY_BLUETOOTH_HEADSET_MODE, value).apply()

    var setupComplete: Boolean
        get() = prefs.getBoolean(KEY_SETUP_COMPLETE, false)
        set(value) = prefs.edit().putBoolean(KEY_SETUP_COMPLETE, value).apply()

    fun recentBaseUrls(): List<String> = loadRecent(KEY_BASE_URL_HISTORY)

    fun recentVoiceUrls(): List<String> = loadRecent(KEY_VOICE_URL_HISTORY)

    fun addRecentBaseUrl(value: String) {
        saveRecent(KEY_BASE_URL_HISTORY, value)
    }

    fun addRecentVoiceUrl(value: String) {
        saveRecent(KEY_VOICE_URL_HISTORY, value)
    }

    private fun loadRecent(key: String): List<String> {
        val raw = prefs.getString(key, "") ?: ""
        return raw.split("|").map { it.trim() }.filter { it.isNotBlank() }
    }

    private fun saveRecent(key: String, value: String) {
        val existing = loadRecent(key).toMutableList()
        existing.removeAll { it.equals(value, ignoreCase = true) }
        existing.add(0, value)
        val trimmed = existing.take(5)
        prefs.edit().putString(key, trimmed.joinToString("|")).apply()
    }

    companion object {
        private const val KEY_DEVICE_TOKEN = "device_token"
        private const val KEY_BASE_URL = "base_url"
        private const val KEY_VOICE_URL = "voice_url"
        private const val KEY_TTS_VOICE_NAME = "tts_voice_name"
        private const val KEY_TTS_SPEECH_RATE = "tts_speech_rate"
        private const val KEY_RESPONSE_LANGUAGE = "response_language"
        private const val KEY_BLUETOOTH_HEADSET_MODE = "bluetooth_headset_mode"
        private const val KEY_SETUP_COMPLETE = "setup_complete"
        private const val KEY_BASE_URL_HISTORY = "base_url_history"
        private const val KEY_VOICE_URL_HISTORY = "voice_url_history"
    }
}
