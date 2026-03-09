package com.jarvis.jarvisremote

class AdaptiveSilenceTracker(
    private val windowMs: Int = 2_000,
) {
    private var speechMs = 0
    private var totalMs = 0
    private var noiseFloor = 30.0

    fun reset() {
        speechMs = 0
        totalMs = 0
        noiseFloor = 30.0
    }

    fun update(isSpeech: Boolean, frameMs: Int, energy: Double) {
        totalMs += frameMs
        if (isSpeech) {
            speechMs += frameMs
        } else {
            noiseFloor = 0.9 * noiseFloor + 0.1 * energy
        }
        if (energy < noiseFloor) {
            noiseFloor = 0.8 * noiseFloor + 0.2 * energy
        }
        if (totalMs > windowMs) {
            val overflow = totalMs - windowMs
            totalMs -= overflow
            val speechDecay = ((overflow / windowMs.toDouble()) * speechMs).toInt()
            speechMs = (speechMs - speechDecay).coerceAtLeast(0)
        }
    }

    fun speechRatio(): Double {
        if (totalMs <= 0) return 0.0
        return speechMs / totalMs.toDouble()
    }

    fun speechMs(): Int = speechMs
    fun totalMs(): Int = totalMs

    fun dynamicSilenceMs(config: ConversationConfig): Int {
        val ratio = speechRatio()
        return when {
            ratio >= 0.7 -> config.minSilenceMs
            ratio <= 0.25 -> config.maxSilenceMs
            else -> {
                val span = config.maxSilenceMs - config.minSilenceMs
                val scaled = config.maxSilenceMs - (ratio - 0.25) / 0.45 * span
                scaled.toInt().coerceIn(config.minSilenceMs, config.maxSilenceMs)
            }
        }
    }

    fun energyThreshold(): Double {
        return maxOf(120.0, noiseFloor * 3.0)
    }
}
