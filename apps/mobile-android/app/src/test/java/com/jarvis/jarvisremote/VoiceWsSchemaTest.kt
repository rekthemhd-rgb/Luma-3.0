package com.jarvis.jarvisremote

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceWsSchemaTest {
    @Test
    fun `validates client audio frame schema`() {
        val ok = mapOf(
            "v" to 1,
            "type" to "AUDIO_FRAME",
            "data_base64" to "abc",
        )
        val bad = mapOf(
            "v" to 1,
            "type" to "AUDIO_FRAME",
        )
        assertTrue(VoiceWsSchema.validateClientPayload(ok))
        assertFalse(VoiceWsSchema.validateClientPayload(bad))
    }

    @Test
    fun `validates server state update schema`() {
        val ok = mapOf(
            "v" to 1,
            "type" to "STATE_UPDATE",
            "ts" to "2026-02-13T00:00:00Z",
        )
        val bad = mapOf(
            "type" to "STATE_UPDATE",
        )
        assertTrue(VoiceWsSchema.validateServerPayload(ok))
        assertFalse(VoiceWsSchema.validateServerPayload(bad))
    }

    @Test
    fun `validates server audio policy schema`() {
        val ok = mapOf(
            "v" to 1,
            "type" to "AUDIO_POLICY",
            "policy" to "duck",
        )
        val bad = mapOf(
            "v" to 1,
            "type" to "AUDIO_POLICY",
        )
        assertTrue(VoiceWsSchema.validateServerPayload(ok))
        assertFalse(VoiceWsSchema.validateServerPayload(bad))
    }
}
