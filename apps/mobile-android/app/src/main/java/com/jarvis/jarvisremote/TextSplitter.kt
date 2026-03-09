package com.jarvis.jarvisremote

object TextSplitter {
    fun splitSentences(text: String): List<String> {
        if (text.isBlank()) return listOf("")
        val sentences = mutableListOf<String>()
        val buffer = StringBuilder()
        for (ch in text) {
            buffer.append(ch)
            if (ch == '.' || ch == '!' || ch == '?') {
                val segment = buffer.toString().trim()
                if (segment.isNotEmpty()) {
                    sentences.add(segment)
                }
                buffer.setLength(0)
            }
        }
        val remainder = buffer.toString().trim()
        if (remainder.isNotEmpty()) {
            sentences.add(remainder)
        }
        return if (sentences.isEmpty()) listOf(text) else sentences
    }
}
