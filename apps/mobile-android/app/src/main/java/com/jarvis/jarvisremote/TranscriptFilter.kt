package com.jarvis.jarvisremote

object TranscriptFilter {
    private val phantomPhrases = listOf(
        "untertitel im auftrag des zdf",
        "untertitel im auftrag des zdf fuer funk",
        "thank you for watching",
        "like and subscribe",
        "subscribe",
        "im going to make a",
        "i am going to make a",
        "i'm going to make a",
        "the power is off",
        "the power is not working",
        "lets try it",
        "let's try it",
        "the end",
    )

    fun isPhantom(text: String?): Boolean {
        if (text.isNullOrBlank()) return false
        val norm = text.trim().lowercase()
            .replace("â€™", "'")
            .replace("`", "'")
        if (phantomPhrases.any { norm.contains(it) }) return true
        val letters = norm.count { it.isLetter() }
        if (letters < 3) return true
        val nonLatin = norm.count { it.isLetter() && it !in 'a'..'z' && it !in "äöüß" }
        if (nonLatin.toDouble() / letters.toDouble() > 0.4) return true
        return false
    }
}
