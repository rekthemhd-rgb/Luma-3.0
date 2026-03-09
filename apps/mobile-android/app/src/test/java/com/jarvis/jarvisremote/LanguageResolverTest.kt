package com.jarvis.jarvisremote

import org.junit.Assert.assertEquals
import org.junit.Test

class LanguageResolverTest {
    @Test
    fun `prefers german cues`() {
        assertEquals("de", LanguageResolver.resolveLanguage("Danke für die Hilfe", "en"))
    }

    @Test
    fun `detects english cues`() {
        assertEquals("en", LanguageResolver.resolveLanguage("Thanks for the help", "de"))
    }
}
