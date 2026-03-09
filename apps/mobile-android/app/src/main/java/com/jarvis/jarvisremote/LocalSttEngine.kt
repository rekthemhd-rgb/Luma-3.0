package com.jarvis.jarvisremote

import android.content.Context
import android.util.Log
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer

class LocalSttEngine(context: Context) {
    private val tag = "LocalSttEngine"
    private val modelManager = VoskModelManager(context.applicationContext)
    private val models = mutableMapOf<String, Model>()
    private var activeKey: String? = null

    data class ModelStatus(val ready: Boolean, val error: String? = null)

    fun isModelReady(language: String): Boolean {
        return modelManager.isModelReady(language)
    }

    fun ensureModel(language: String): ModelStatus {
        return try {
            getModel(language)
            ModelStatus(true)
        } catch (ex: Throwable) {
            Log.w(tag, "Model ensure failed", ex)
            ModelStatus(false, ex.message ?: "download_failed")
        }
    }

    @Synchronized
    fun release() {
        models.values.forEach {
            try {
                it.close()
            } catch (_: Throwable) {
            }
        }
        models.clear()
        activeKey = null
    }

    @Synchronized
    private fun getModel(language: String): Model {
        val key = language.lowercase().split("-", limit = 2)[0]
        if (activeKey != null && activeKey != key) {
            release()
        }
        val cached = models[key]
        if (cached != null) return cached
        val modelDir = modelManager.ensureModel(language)
        val model = Model(modelDir.absolutePath)
        models.clear()
        models[key] = model
        activeKey = key
        return model
    }

    fun transcribePcm(pcm: ByteArray, sampleRate: Int, language: String): String {
        if (pcm.isEmpty()) return ""
        return try {
            val model = getModel(language)
            val recognizer = Recognizer(model, sampleRate.toFloat())
            recognizer.acceptWaveForm(pcm, pcm.size)
            val resultJson = recognizer.finalResult ?: ""
            recognizer.close()
            parseText(resultJson)
        } catch (ex: Throwable) {
            Log.w(tag, "STT failed", ex)
            ""
        }
    }

    private fun parseText(resultJson: String): String {
        return try {
            val text = JSONObject(resultJson).optString("text", "").trim()
            text
        } catch (ex: Exception) {
            Log.w(tag, "STT parse failed", ex)
            ""
        }
    }

    private fun normalizePcm(pcm: ByteArray): ByteArray {
        return pcm
    }

    private fun normalizePcmUnused(pcm: ByteArray): ByteArray {
        var max = 1
        var i = 0
        while (i < pcm.size - 1) {
            val sample = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xFF)).toShort().toInt()
            val abs = kotlin.math.abs(sample)
            if (abs > max) max = abs
            i += 2
        }
        val target = 18000
        val gain = (target.toDouble() / max.toDouble()).coerceAtMost(4.0)
        if (gain <= 1.05) return pcm
        val out = ByteArray(pcm.size)
        i = 0
        while (i < pcm.size - 1) {
            val sample = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xFF)).toShort().toInt()
            val scaled = (sample * gain).toInt().coerceIn(-32768, 32767)
            out[i] = (scaled and 0xFF).toByte()
            out[i + 1] = ((scaled shr 8) and 0xFF).toByte()
            i += 2
        }
        return out
    }
}
