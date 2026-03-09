package com.jarvis.jarvisremote

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.view.KeyEvent
import androidx.core.content.ContextCompat

class HeadsetButtonReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_MEDIA_BUTTON) return
        val event = intent.getParcelableExtra<KeyEvent>(Intent.EXTRA_KEY_EVENT) ?: return
        if (event.action != KeyEvent.ACTION_UP) return
        val shouldStart = when (event.keyCode) {
            KeyEvent.KEYCODE_HEADSETHOOK,
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE,
            KeyEvent.KEYCODE_MEDIA_PLAY -> true
            else -> false
        }
        if (!shouldStart) return
        val serviceIntent = Intent(context, JarvisWakeService::class.java).apply {
            action = JarvisWakeService.ACTION_START_PTT
        }
        ContextCompat.startForegroundService(context, serviceIntent)
    }
}
