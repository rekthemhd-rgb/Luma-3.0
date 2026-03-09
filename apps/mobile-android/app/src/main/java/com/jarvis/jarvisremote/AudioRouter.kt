package com.jarvis.jarvisremote

import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build

class AudioRouter(private val context: Context) {
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var ducked = false

    fun resolveBluetooth(useBluetooth: Boolean): Boolean {
        if (!useBluetooth) return false
        return hasBluetoothDevice()
    }

    fun enterConversationMode(useBluetooth: Boolean) {
        val useBt = resolveBluetooth(useBluetooth)
        audioManager.mode = if (useBt) AudioManager.MODE_IN_COMMUNICATION else AudioManager.MODE_NORMAL
        try {
            @Suppress("DEPRECATION")
            audioManager.isMicrophoneMute = false
        } catch (_: Exception) {
        }
        requestFocus(if (useBt) AudioManager.STREAM_VOICE_CALL else AudioManager.STREAM_MUSIC)
        routeOutput(useBt)
        routeInput(useBt)
    }

    fun enterSpeakingMode(useBluetooth: Boolean) {
        val useBt = resolveBluetooth(useBluetooth)
        audioManager.mode = if (useBt) AudioManager.MODE_IN_COMMUNICATION else AudioManager.MODE_NORMAL
        requestFocus(if (useBt) AudioManager.STREAM_VOICE_CALL else AudioManager.STREAM_MUSIC)
        if (!useBt) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioManager.clearCommunicationDevice()
            } else {
                audioManager.stopBluetoothSco()
                audioManager.isBluetoothScoOn = false
            }
            audioManager.isSpeakerphoneOn = true
        }
        routeOutput(useBt)
        if (!useBt) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioManager.clearCommunicationDevice()
            } else {
                audioManager.stopBluetoothSco()
                audioManager.isBluetoothScoOn = false
            }
        }
    }

    fun release() {
        setPlaybackDucking(false)
        audioManager.mode = AudioManager.MODE_NORMAL
        abandonFocus()
    }

    fun setPlaybackDucking(enabled: Boolean) {
        val stream = AudioManager.STREAM_MUSIC
        if (enabled == ducked) return
        ducked = enabled
        try {
            val direction = if (enabled) AudioManager.ADJUST_LOWER else AudioManager.ADJUST_RAISE
            repeat(3) {
                @Suppress("DEPRECATION")
                audioManager.adjustStreamVolume(stream, direction, 0)
            }
        } catch (_: Exception) {
        }
    }

    private fun requestFocus(stream: Int) {
        audioManager.requestAudioFocus(
            AudioManager.OnAudioFocusChangeListener { },
            stream,
            AudioManager.AUDIOFOCUS_GAIN
        )
    }

    private fun abandonFocus() {
        audioManager.abandonAudioFocus(null)
    }

    private fun routeInput(useBluetooth: Boolean) {
        if (!useBluetooth) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audioManager.clearCommunicationDevice()
            } else {
                audioManager.stopBluetoothSco()
                audioManager.isBluetoothScoOn = false
            }
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val device = audioManager.availableCommunicationDevices
                .firstOrNull { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
            if (device != null) {
                audioManager.setCommunicationDevice(device)
            }
        } else {
            audioManager.startBluetoothSco()
            audioManager.isBluetoothScoOn = true
        }
    }

    private fun routeOutput(useBluetooth: Boolean) {
        if (useBluetooth) {
            audioManager.isSpeakerphoneOn = false
            return
        }
        audioManager.isSpeakerphoneOn = true
    }

    private fun hasBluetoothDevice(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            audioManager.availableCommunicationDevices.any { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        } else {
            audioManager.isBluetoothScoAvailableOffCall
        }
    }
}
