package com.jarvis.jarvisremote

object StopPhraseDetector {
    private val de = setOf(
        "stop",
        "stopp",
        "danke",
        "das war's",
        "das wars",
        "passt",
        "genug",
    )
    private val en = setOf(
        "stop",
        "thanks",
        "that's all",
        "thats all",
        "cancel",
        "goodbye",
    )

    fun isStopPhrase(text: String?): Boolean {
        if (text.isNullOrBlank()) return false
        val normalized = normalize(text)
        val phrases = de + en
        for (phrase in phrases) {
            if (normalized == phrase) return true
            if (normalized.startsWith("$phrase ")) return true
            if (normalized.endsWith(" $phrase")) return true
            if (normalized.contains(" $phrase ")) return true
        }
        return false
    }

    fun stopResponse(language: String?): String {
        return if ((language ?: "de").lowercase().startsWith("de")) "Alles klar." else "All right."
    }

    fun normalize(text: String): String {
        return text.trim().lowercase()
            .replace("â€™", "'")
            .replace("`", "'")
    }
}
