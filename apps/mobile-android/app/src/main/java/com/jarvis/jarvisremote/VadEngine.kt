package com.jarvis.jarvisremote

data class VadDecision(
    val isSpeech: Boolean,
    val speechStarted: Boolean,
    val shouldEnd: Boolean,
    val elapsedMs: Long,
    val silenceMs: Long,
    val thresholdMs: Int,
    val energy: Double,
)

class VadEngine(
    private val config: ConversationConfig,
) {
    private val tracker = AdaptiveSilenceTracker()
    private var listeningStartedAtMs: Long = 0
    private var lastSpeechAtMs: Long = 0
    private var hasSpeech = false
    private var speechStreak = 0
    private var firstSpeechAtMs: Long = 0

    fun reset(nowMs: Long) {
        tracker.reset()
        listeningStartedAtMs = nowMs
        lastSpeechAtMs = 0L
        hasSpeech = false
        speechStreak = 0
        firstSpeechAtMs = 0L
    }

    fun hasSpeech(): Boolean = hasSpeech

    fun listeningElapsedMs(nowMs: Long): Long {
        return if (listeningStartedAtMs > 0) nowMs - listeningStartedAtMs else 0L
    }

    fun processFrame(pcm: ByteArray, frameMs: Int, nowMs: Long): VadDecision {
        val energy = pcmEnergy(pcm)
        val threshold = tracker.energyThreshold()
        val isSpeech = energy >= threshold
        if (isSpeech) {
            speechStreak += 1
        } else {
            speechStreak = 0
        }
        val speechStarted = !hasSpeech && speechStreak >= 4
        if (isSpeech) {
            lastSpeechAtMs = nowMs
            hasSpeech = true
            if (firstSpeechAtMs == 0L) {
                firstSpeechAtMs = nowMs
            }
        }
        tracker.update(isSpeech, frameMs, energy)
        val elapsedMs = if (listeningStartedAtMs > 0) nowMs - listeningStartedAtMs else 0L
        val silenceMs = if (lastSpeechAtMs > 0) nowMs - lastSpeechAtMs else 0L
        var thresholdMs = tracker.dynamicSilenceMs(config)
        if (elapsedMs < config.silenceWarmupMs || tracker.speechMs() < config.minSpeechMs) {
            thresholdMs = maxOf(thresholdMs, config.baseSilenceMs)
        }
        var shouldEnd = false
        val utteranceMs = if (firstSpeechAtMs > 0) nowMs - firstSpeechAtMs else 0L
        if (hasSpeech && silenceMs >= thresholdMs && elapsedMs >= config.minListenMs) {
            shouldEnd = tracker.speechMs() >= config.minSpeechMs && utteranceMs >= config.minUtteranceMs
        }
        if (!shouldEnd && elapsedMs >= config.maxListenMs && silenceMs >= thresholdMs) {
            shouldEnd = tracker.speechMs() >= config.minSpeechMs && utteranceMs >= config.minUtteranceMs
        }
        return VadDecision(
            isSpeech = isSpeech,
            speechStarted = speechStarted,
            shouldEnd = shouldEnd,
            elapsedMs = elapsedMs,
            silenceMs = silenceMs,
            thresholdMs = thresholdMs,
            energy = energy,
        )
    }

    private fun pcmEnergy(pcm: ByteArray): Double {
        if (pcm.isEmpty()) return 0.0
        var total = 0.0
        var count = 0
        var i = 0
        while (i < pcm.size - 1) {
            val sample = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xFF)).toShort()
            total += kotlin.math.abs(sample.toInt())
            count += 1
            i += 2
        }
        return if (count == 0) 0.0 else total / count
    }
}
