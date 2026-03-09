package com.jarvis.jarvisremote

import androidx.compose.runtime.mutableStateListOf
import android.os.Handler
import android.os.Looper
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

object DebugLog {
    private const val maxLines = 200
    private val formatter = SimpleDateFormat("HH:mm:ss.SSS", Locale.US)
    private val mainHandler = Handler(Looper.getMainLooper())
    val lines = mutableStateListOf<String>()

    fun add(tag: String, message: String) {
        val stamp = formatter.format(Date())
        val line = "$stamp [$tag] $message"
        if (Looper.myLooper() == Looper.getMainLooper()) {
            appendLine(line)
            return
        }
        mainHandler.post {
            appendLine(line)
        }
    }

    private fun appendLine(line: String) {
        if (lines.size >= maxLines) {
            lines.removeAt(0)
        }
        lines.add(line)
    }

    fun clear() {
        lines.clear()
    }
}
