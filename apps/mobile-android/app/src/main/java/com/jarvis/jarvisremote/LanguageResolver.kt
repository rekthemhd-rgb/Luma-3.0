package com.jarvis.jarvisremote

object LanguageResolver {
    fun resolveLanguage(text: String?, fallback: String? = "de"): String {
        if (!text.isNullOrBlank()) {
            val normalized = text.lowercase()
            if (normalized.contains(" danke") || normalized.contains(" bitte") || normalized.contains(" ja") ||
                normalized.contains(" nein") || normalized.contains(" das ") || normalized.contains("ä") ||
                normalized.contains("ö") || normalized.contains("ü") || normalized.contains("ß")
            ) {
                return "de"
            }
            if (normalized.contains(" thanks") || normalized.contains(" please") ||
                normalized.contains(" yes") || normalized.contains(" no") || normalized.contains(" the ")
            ) {
                return "en"
            }
        }
        return (fallback ?: "de").lowercase().split("-", limit = 2)[0]
    }
}
