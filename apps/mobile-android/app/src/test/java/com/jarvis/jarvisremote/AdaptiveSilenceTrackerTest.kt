package com.jarvis.jarvisremote

import org.junit.Assert.assertTrue
import org.junit.Test

class AdaptiveSilenceTrackerTest {
    @Test
    fun `dynamic silence adapts to speech ratio`() {
        val config = ConversationConfig()
        val tracker = AdaptiveSilenceTracker()
        repeat(20) { tracker.update(isSpeech = true, frameMs = 100, energy = 1000.0) }
        val fast = tracker.dynamicSilenceMs(config)
        tracker.reset()
        repeat(20) { tracker.update(isSpeech = false, frameMs = 100, energy = 50.0) }
        val slow = tracker.dynamicSilenceMs(config)
        assertTrue(fast <= config.baseSilenceMs)
        assertTrue(slow >= config.baseSilenceMs)
        assertTrue(fast >= config.minSilenceMs)
        assertTrue(slow <= config.maxSilenceMs)
    }
}
