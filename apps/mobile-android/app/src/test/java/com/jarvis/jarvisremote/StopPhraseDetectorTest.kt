package com.jarvis.jarvisremote

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class StopPhraseDetectorTest {
    @Test
    fun `detects german stop phrases`() {
        assertTrue(StopPhraseDetector.isStopPhrase("danke"))
        assertTrue(StopPhraseDetector.isStopPhrase("das war's"))
        assertTrue(StopPhraseDetector.isStopPhrase("passt"))
    }

    @Test
    fun `detects english stop phrases`() {
        assertTrue(StopPhraseDetector.isStopPhrase("stop"))
        assertTrue(StopPhraseDetector.isStopPhrase("that's all"))
        assertTrue(StopPhraseDetector.isStopPhrase("cancel"))
    }

    @Test
    fun `ignores non stop phrases`() {
        assertFalse(StopPhraseDetector.isStopPhrase("weiter"))
        assertFalse(StopPhraseDetector.isStopPhrase("hello there"))
    }
}
