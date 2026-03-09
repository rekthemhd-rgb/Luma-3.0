package com.jarvis.jarvisremote

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.media.MediaRecorder
import android.media.AudioAttributes
import android.os.Build
import android.os.IBinder
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import java.io.ByteArrayOutputStream
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class JarvisWakeService : Service() {
    private val tag = "JarvisWakeService"
    private var api: JarvisApi? = null
    private var voiceWsSession: VoiceWsSession? = null
    private lateinit var audioRouter: AudioRouter
    private var useBluetooth = false
    private val stateMachine = ConversationStateMachine()
    private val config = ConversationConfig()
    private val vadEngine = VadEngine(config)
    private lateinit var localStt: LocalSttEngine
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val sttInProgress = AtomicBoolean(false)
    private val modelInitInProgress = AtomicBoolean(false)
    private var audioRecord: AudioRecord? = null
    private var captureThread: Thread? = null
    private val captureRunning = AtomicBoolean(false)
    private val prebuffer = ByteArrayOutputStream()
    private val utteranceBuffer = ByteArrayOutputStream()
    private var utteranceBytes = 0
    private val utteranceMaxBytes = 16000 * 2 * 20
    private var prebufferMaxBytes = 0
    private var waitingDeadlineMs = 0L
        private var stopRequested = false
    private var lastLanguage = "de"
    private var sessionLanguage: String? = null
    private var lastAssistantText = ""
    private var lastUserWasWeather = false
    private var tailSilenceMs = 0L
    private var thinkingStartedMs = 0L
    private var kickStartUntilMs = 0L
    private var speechStartedAtMs = 0L
    private var lastEnergy = 0.0
    private var audioSource = MediaRecorder.AudioSource.MIC
    private var energySampleCount = 0
    private var lastEnergyLogMs = 0L
    private var lastSourceSwitchMs = 0L
    private var currentAudioSource = MediaRecorder.AudioSource.MIC
    private val audioSources = listOf(MediaRecorder.AudioSource.MIC)
    private var audioSourceIndex = 0
    private val sampleRates = listOf(16000)
    private var sampleRateIndex = 0
    private var currentSampleRate = 16000
    @Volatile private var pendingAudioSource: Int? = null
    @Volatile private var pendingSampleRate: Int? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var pendingSpeakText: String? = null
    private val ttsQueue: ArrayDeque<String> = ArrayDeque()
    private var ttsStopAfterSentence = false
    private var bargeInRequested = false
    private var bargeInFrames = 0
    private val sourceDebugFrames = mutableMapOf<Int, Int>()
    private var zeroEnergySinceMs = 0L
    // Keep recognition local-by-default for robustness on-device.
    // WS is still used for wake/session control and command execution.
    private val preferWsAudioStreaming = false
    private val enableVoiceWs = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        ensureChannel()
        audioRouter = AudioRouter(this)
        initLocalTts()
        localStt = LocalSttEngine(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START_PTT -> {
                if (stateMachine.state != ConversationState.IDLE) {
                    DebugLog.add(tag, "START_PTT ignored; conversation already active")
                } else {
                    startConversation()
                }
                return START_STICKY
            }
            ACTION_STOP_CONVERSATION -> {
                stopConversation()
                return START_STICKY
            }
        }
        return START_NOT_STICKY
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (level >= TRIM_MEMORY_RUNNING_LOW) {
            try {
                localStt.release()
            } catch (_: Exception) {
            }
        }
    }
    override fun onDestroy() {
        stopConversation()
        tts?.shutdown()
        tts = null
        audioRouter.release()
        super.onDestroy()
    }

    private fun startConversation() {
        val store = TokenStore(this)
        val deviceToken = store.deviceToken
        val baseUrl = store.baseUrl
        if (baseUrl.isNullOrBlank() || deviceToken.isNullOrBlank()) {
            Log.w(tag, "Missing baseUrl/deviceToken")
            DebugLog.add(tag, "Missing baseUrl/deviceToken")
            return
        }
        api = JarvisApi(baseUrl)
        startForeground(NOTIFICATION_ID, buildNotification("Listening"))
        useBluetooth = audioRouter.resolveBluetooth(store.bluetoothHeadsetMode)
        audioRouter.enterConversationMode(useBluetooth)
        stopRequested = false
                bargeInRequested = false
        lastLanguage = store.responseLanguage ?: "de"
        sessionLanguage = null
        energySampleCount = 0
                zeroEnergySinceMs = 0L
        sourceDebugFrames.clear()
        lastSourceSwitchMs = 0L
        sampleRateIndex = 0
        currentSampleRate = sampleRates[sampleRateIndex]
        currentAudioSource = if (useBluetooth) {
            MediaRecorder.AudioSource.VOICE_COMMUNICATION
        } else {
            MediaRecorder.AudioSource.MIC
        }
        audioSourceIndex = audioSources.indexOf(currentAudioSource).coerceAtLeast(0)
        val now = System.currentTimeMillis()
        kickStartUntilMs = now + 500L
        vadEngine.reset(now)
        prebuffer.reset()
        utteranceBuffer.reset()
        utteranceBytes = 0
        prebufferMaxBytes = (16000 * 2 * config.prebufferMs / 1000).coerceAtLeast(1600)
        val wsPreferred = preferWsAudioStreaming && voiceWsSession != null
        if (!localStt.isModelReady(lastLanguage) && !wsPreferred) {
            transition(ConversationEvent.START)
            updateNotification("Loading model")
            broadcastAssistantText(if (lastLanguage.startsWith("de")) "Lade Sprachmodell..." else "Loading speech model...")
            ensureModelAsync(lastLanguage)
            return
        }
        transition(ConversationEvent.START)
        updateNotification("Listening")
        ioExecutor.execute {
            val resolvedToken = ensureVoiceDeviceToken(store, deviceToken)
            if (resolvedToken == null) {
                val msg = if (lastLanguage.startsWith("de")) {
                    "Device-Token ungueltig. Bitte in Setup neu koppeln."
                } else {
                    "Device token invalid. Please pair again in setup."
                }
                DebugLog.add(tag, "Token validation failed")
                broadcastAssistantText(msg)
                stopConversation()
                return@execute
            }
            if (resolvedToken != deviceToken) {
                DebugLog.add(tag, "Device token auto-refreshed")
            }
            if (enableVoiceWs) {
                startVoiceWebSocket(baseUrl, resolvedToken)
            } else {
                DebugLog.add(tag, "Voice WS disabled; using local STT + REST command path")
            }
        }
        startCapture()
    }

    private fun ensureVoiceDeviceToken(store: TokenStore, currentToken: String): String? {
        val backend = api ?: return currentToken
        return try {
            val whoami = backend.whoamiDevice(currentToken)
            if (whoami.statusCode == 200 && whoami.scopes.contains("voice:write")) {
                return currentToken
            }
            if (whoami.statusCode == -1) {
                // Network not reachable right now; keep local token and continue.
                return currentToken
            }
            val pairing = backend.startPairingCode(null)
            val code = pairing.pairingCode
            if (pairing.statusCode !in 200..299 || code.isNullOrBlank()) {
                return null
            }
            val deviceName = "android-${Build.MODEL}".take(48)
            val registered = backend.registerDevice(code, deviceName)
            val freshToken = registered.response?.token
            if (registered.statusCode !in 200..299 || freshToken.isNullOrBlank()) {
                return null
            }
            store.deviceToken = freshToken
            return freshToken
        } catch (ex: Exception) {
            Log.w(tag, "Token validation failed", ex)
            null
        }
    }

    private fun stopConversation() {
        stopRequested = false
        bargeInRequested = false
        sessionLanguage = null
        modelInitInProgress.set(false)
        api = null
        voiceWsSession?.stop()
        voiceWsSession = null
        stopCapture()
        try {
            localStt.release()
        } catch (_: Exception) {
        }
        ttsQueue.clear()
        tts?.stop()
        audioRouter.setPlaybackDucking(false)
        stateMachine.force(ConversationState.IDLE)
        broadcastVoiceState(ConversationState.IDLE.name)
        updateNotification("Idle")
        stopForeground(STOP_FOREGROUND_DETACH)
        stopSelf()
    }

        private fun transition(event: ConversationEvent) {
        val newState = stateMachine.transition(event)
        val now = System.currentTimeMillis()
        if (newState == ConversationState.THINKING) {
            thinkingStartedMs = now
            stopCapture()
        } else {
            thinkingStartedMs = 0L
        }
        if (newState == ConversationState.SPEAKING) {
            stopCapture()
        }
        if (newState == ConversationState.LISTENING_USER) {
            speechStartedAtMs = 0L
            vadEngine.reset(now)
            kickStartUntilMs = now + 800L
            if (!captureRunning.get()) {
                startCapture()
            }
        }
        broadcastVoiceState(newState.name)
    }

    private fun startCapture() {
        if (captureRunning.getAndSet(true)) return
        startCaptureInternal()
    }

    private fun startCaptureInternal() {
        val sampleRate = currentSampleRate
        val channelConfig = AudioFormat.CHANNEL_IN_MONO
        val audioFormat = AudioFormat.ENCODING_PCM_16BIT
        val minBuffer = AudioRecord.getMinBufferSize(sampleRate, channelConfig, audioFormat)
        if (minBuffer <= 0) {
            Log.w(tag, "AudioRecord buffer error")
            DebugLog.add(tag, "AudioRecord buffer error")
            stopConversation()
            return
        }
        audioSource = currentAudioSource
        audioRecord = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            val format = AudioFormat.Builder()
                .setSampleRate(sampleRate)
                .setEncoding(audioFormat)
                .setChannelMask(channelConfig)
                .build()
            val builder = AudioRecord.Builder()
                .setAudioSource(audioSource)
                .setAudioFormat(format)
                .setBufferSizeInBytes(minBuffer * 2)
            builder.build()
        } else {
            AudioRecord(
                audioSource,
                sampleRate,
                channelConfig,
                audioFormat,
                minBuffer * 2,
            )
        }
        try {
            if (AcousticEchoCanceler.isAvailable()) {
                AcousticEchoCanceler.create(audioRecord!!.audioSessionId)?.enabled = true
            }
            if (NoiseSuppressor.isAvailable()) {
                NoiseSuppressor.create(audioRecord!!.audioSessionId)?.enabled = true
            }
        } catch (_: Exception) {
        }
        audioRecord?.startRecording()
        val micMuted = try {
            val mgr = getSystemService(Context.AUDIO_SERVICE) as android.media.AudioManager
            @Suppress("DEPRECATION")
            mgr.isMicrophoneMute
        } catch (_: Exception) {
            null
        }
        DebugLog.add(tag, "AudioRecord started source=$audioSource rate=$sampleRate micMuted=$micMuted")
        Log.i(tag, "AudioRecord started source=$audioSource rate=$sampleRate micMuted=$micMuted")
        captureThread = Thread {
            val buffer = ByteArray(minBuffer)
            while (captureRunning.get()) {
                val read = audioRecord?.read(buffer, 0, buffer.size) ?: break
                if (read <= 0) continue
                val frame = buffer.copyOf(read)
                debugPcmSample(frame, audioSource, read)
                val now = System.currentTimeMillis()
                handleAudioFrame(frame, sampleRate, now)
                handleTimeouts(now)
                val requested = pendingAudioSource
                val requestedRate = pendingSampleRate
                if (requested != null || requestedRate != null) {
                    pendingAudioSource = null
                    pendingSampleRate = null
                    switchAudioSource(requested ?: currentAudioSource, requestedRate ?: currentSampleRate)
                    break
                }
            }
        }.apply { start() }
    }

    private fun stopCapture() {
        captureRunning.set(false)
        try {
            audioRecord?.stop()
        } catch (_: Exception) {
        }
        audioRecord?.release()
        audioRecord = null
        captureThread?.interrupt()
        captureThread = null
    }

    private fun switchAudioSource(newSource: Int, newRate: Int) {
        Log.i(tag, "Switching audio source to $newSource rate=$newRate")
        DebugLog.add(tag, "Switching audio source to $newSource rate=$newRate")
        sourceDebugFrames[newSource] = 0
        captureRunning.set(false)
        try {
            audioRecord?.stop()
        } catch (_: Exception) {
        }
        audioRecord?.release()
        audioRecord = null
        captureThread?.interrupt()
        captureThread = null
        currentAudioSource = newSource
        currentSampleRate = newRate
        captureRunning.set(true)
        startCaptureInternal()
    }

    private fun debugPcmSample(frame: ByteArray, source: Int, read: Int) {
        val count = sourceDebugFrames.getOrDefault(source, 0)
        if (count >= 3) return
        var min = Int.MAX_VALUE
        var max = Int.MIN_VALUE
        var i = 0
        while (i < frame.size - 1) {
            val sample = ((frame[i + 1].toInt() shl 8) or (frame[i].toInt() and 0xFF)).toShort().toInt()
            if (sample < min) min = sample
            if (sample > max) max = sample
            i += 2
        }
        val msg = "PCM sample source=$source read=$read min=$min max=$max"
        DebugLog.add(tag, msg)
        Log.i(tag, msg)
        sourceDebugFrames[source] = count + 1
    }

    private fun handleAudioFrame(frame: ByteArray, sampleRate: Int, now: Long) {
        when (stateMachine.state) {
            ConversationState.SPEAKING -> return
            ConversationState.THINKING,
            ConversationState.IDLE -> return
            else -> Unit
        }
        if (preferWsAudioStreaming && (voiceWsSession?.isReady() == true)) {
            voiceWsSession?.sendAudioFrame(frame, sampleRate, 1)
            return
        }
        val frameMs = ((frame.size / 2.0) / sampleRate * 1000.0).toInt().coerceAtLeast(10)
        val decision = vadEngine.processFrame(frame, frameMs, now)
        val state = stateMachine.state
                if (state == ConversationState.LISTENING_USER) {
            lastEnergy = decision.energy
            energySampleCount += 1
            val nowLog = System.currentTimeMillis()
            if (nowLog - lastEnergyLogMs > 5000) {
                lastEnergyLogMs = nowLog
                val msg = "Energy=${"%.1f".format(lastEnergy)} speech=${decision.isSpeech} started=${decision.speechStarted} silence=${decision.silenceMs} thrMs=${decision.thresholdMs} source=$audioSource state=$state"
                DebugLog.add(tag, msg)
                Log.i(tag, msg)
            }
            if (now < kickStartUntilMs) {
                appendUtterance(frame)
                return
            }
            if (decision.speechStarted) {
                waitingDeadlineMs = 0L
                speechStartedAtMs = now
                utteranceBuffer.reset()
                utteranceBytes = 0
                flushPrebuffer()
                appendUtterance(frame)
            } else if (decision.isSpeech || vadEngine.hasSpeech()) {
                appendUtterance(frame)
            } else {
                bufferPreSpeech(frame, decision.energy)
            }
            if (decision.shouldEnd && !sttInProgress.get()) {
                finalizeUtterance(sampleRate)
            }
            return
        }
    }

    private fun handleTimeouts(now: Long) {
        when (stateMachine.state) {
                        ConversationState.LISTENING_USER -> {
                if (!vadEngine.hasSpeech() && waitingDeadlineMs <= 0L && vadEngine.listeningElapsedMs(now) >= config.maxListenMs) {
                    restartListeningWindow(now)
                    return
                }
                if (waitingDeadlineMs > 0L && now >= waitingDeadlineMs) {
                    restartListeningWindow(now)
                }
            }
            ConversationState.THINKING -> {
                if (thinkingStartedMs > 0L && now - thinkingStartedMs > 20_000L) {
                    val prompt = if (lastLanguage.startsWith("de")) {
                        "Entschuldige, ich habe gerade keine Antwort."
                    } else {
                        "Sorry, I didn't get a response."
                    }
                    transition(ConversationEvent.RESPONSE_READY)
                    speakLocal(prompt, lastLanguage, endAfter = false)
                }
            }
            else -> Unit
        }
    }

    private fun restartListeningWindow(now: Long) {
        stateMachine.force(ConversationState.LISTENING_USER)
        broadcastVoiceState(ConversationState.LISTENING_USER.name)
        vadEngine.reset(now)
        waitingDeadlineMs = 0L
        tailSilenceMs = 0L
        thinkingStartedMs = 0L
        kickStartUntilMs = now + 300L
        updateNotification("Listening")
        if (!captureRunning.get()) {
            startCapture()
        }
    }

    private fun estimateWaitMs(): Long {
        val assistant = lastAssistantText
        if (assistant.isBlank()) return config.waitMinMs.toLong()
        val words = assistant.trim().split(Regex("\\s+")).size
        if (words <= 6) return config.waitMinMs.toLong()
        if (words >= 18) return config.waitMaxMs.toLong()
        val scale = (words - 6) / 12.0
        return (config.waitMinMs + scale * (config.waitMaxMs - config.waitMinMs)).toLong()
    }

    private fun shouldRetryLocation(userText: String, replyText: String): Boolean {
        if (!containsLocationLeak(replyText)) return false
        return !containsLocationRequest(userText)
    }

    private fun containsLocationLeak(text: String): Boolean {
        val t = text.lowercase()
        if (Regex("\\b-?\\d+\\.\\d+\\s*,\\s*-?\\d+\\.\\d+\\b").containsMatchIn(t)) return true
        return t.contains("standort") || t.contains("location") || t.contains("koordinat") ||
            t.contains("coordinates") || t.contains("gps") || t.contains("position") ||
            t.contains("lat") || t.contains("lon") || t.contains("latitude") || t.contains("longitude")
    }

    private fun containsLocationRequest(text: String): Boolean {
        val t = text.lowercase()
        return t.contains("wo bin ich") || t.contains("standort") || t.contains("location") ||
            t.contains("wo befinde ich mich") || t.contains("wo bin ich gerade")
    }

    private fun sanitizeReply(replyText: String, userText: String, language: String): String {
        if (!containsLocationRequest(userText) && containsLocationLeak(replyText)) {
            val stripped = stripLocationSentences(replyText)
            if (stripped.isNotBlank()) return stripped
            return "Okay."
        }
        if (!isWeatherRequest(userText) && containsWeatherKeyword(replyText)) {
            return if (language.startsWith("de")) {
                "Alles klar. Was genau moechtest du wissen?"
            } else {
                "Got it. What exactly would you like to know about your plan?"
            }
        }
        return replyText
    }

    private fun stripLocationSentences(text: String): String {
        val parts = text.split(Regex("(?<=[.!?])\\s+"))
        val kept = parts.filter { !containsLocationLeak(it) }
        var joined = kept.joinToString(" ").trim()
        joined = Regex("\\b-?\\d+\\.\\d+\\s*,\\s*-?\\d+\\.\\d+\\b").replace(joined, "").trim()
        return joined
    }
    private fun isWeatherRequest(text: String): Boolean {
        val t = text.lowercase()
        return t.contains("wetter") || t.contains("weather") || t.contains("forecast") ||
            t.contains("temperatur") || t.contains("temperaturen") || t.contains("regen") ||
            t.contains("sonne") || t.contains("wind") || t.contains("niederschlag")
    }
    private fun shouldRetryWeather(userText: String, replyText: String): Boolean {
        if (!containsWeatherKeyword(replyText)) return false
        return !containsWeatherKeyword(userText)
    }

    private fun containsWeatherKeyword(text: String): Boolean {
        val t = text.lowercase()
        return t.contains("wetter") || t.contains("weather") || t.contains("forecast") ||
            t.contains("temperatur") || t.contains("temperaturen") || t.contains("regen") ||
            t.contains("sonne") || t.contains("cloud")
    }
    private fun bufferPreSpeech(frame: ByteArray, energy: Double) {
        if (energy < 30.0) return
        if (prebuffer.size() >= prebufferMaxBytes) return
        prebuffer.write(frame)
    }

    private fun maybeSwitchAudioSource() {
    }

    private fun flushPrebuffer() {
        if (prebuffer.size() == 0) return
        val data = prebuffer.toByteArray()
        prebuffer.reset()
        appendUtterance(data)
        DebugLog.add(tag, "Flushed prebuffer bytes=${data.size}")
    }

    private fun appendUtterance(frame: ByteArray) {
        if (utteranceBytes + frame.size > utteranceMaxBytes) return
        utteranceBuffer.write(frame)
        utteranceBytes += frame.size
    }

        private fun finalizeUtterance(sampleRate: Int) {
        if (!sttInProgress.compareAndSet(false, true)) return
        transition(ConversationEvent.SPEECH_END)
        val pcm = utteranceBuffer.toByteArray()
        utteranceBuffer.reset()
        utteranceBytes = 0
        val durationMs = ((pcm.size / 2.0) / sampleRate * 1000.0).toLong()
        val energy = pcmEnergy(pcm)
        if (durationMs < config.minUtteranceMs || energy < 55.0) {
            DebugLog.add(tag, "Local STT skipped duration=${durationMs}ms energy=${"%.1f".format(energy)}")
            sttInProgress.set(false)
            onTranscriptResult("", silent = true)
            return
        }
        DebugLog.add(tag, "Local STT start bytes=${pcm.size} rate=$sampleRate")
        ioExecutor.execute {
            try {
                val language = lastLanguage
                val transcript = localStt.transcribePcm(pcm, sampleRate, language)
                if (transcript.isBlank()) {
                    onTranscriptResult("", silent = true)
                    return@execute
                }
                DebugLog.add(tag, "Local STT text=${transcript.take(80)}")
                onTranscriptResult(transcript)
            } catch (ex: Exception) {
                Log.w(tag, "Local STT failed", ex)
                DebugLog.add(tag, "Local STT failed: ${ex.message}")
                onTranscriptResult("", silent = true)
            } finally {
                try {
                    localStt.release()
                } catch (_: Exception) {
                }
                sttInProgress.set(false)
            }
        }
    }

    private fun ensureModelAsync(language: String) {
        if (!modelInitInProgress.compareAndSet(false, true)) return
        ioExecutor.execute {
            try {
                val status = localStt.ensureModel(language)
                if (!status.ready) {
                    val msg = status.error ?: "download_failed"
                    DebugLog.add(tag, "Model download failed: $msg")
                    val text = if (language.startsWith("de")) {
                        "Model download failed: $msg"
                    } else {
                        "Model download failed: $msg"
                    }
                    broadcastAssistantText(text)
                    modelInitInProgress.set(false)
                    return@execute
                }
                DebugLog.add(tag, "Model ready for $language")
                modelInitInProgress.set(false)
                transition(ConversationEvent.START)
                updateNotification("Listening")
                startCapture()
            } catch (ex: Exception) {
                DebugLog.add(tag, "Model download error: ${ex.message}")
                val text = if (language.startsWith("de")) {
                    "Model download failed: ${ex.message}"
                } else {
                    "Model download failed: ${ex.message}"
                }
                broadcastAssistantText(text)
                modelInitInProgress.set(false)
            }
        }
    }

    private fun onTranscriptResult(text: String, silent: Boolean = false) {
        if (text.isBlank()) {
            if (silent) {
                stateMachine.force(ConversationState.LISTENING_USER)
                broadcastVoiceState(ConversationState.LISTENING_USER.name)
                val now = System.currentTimeMillis()
                vadEngine.reset(now)
                waitingDeadlineMs = 0L
                                tailSilenceMs = 0L
                thinkingStartedMs = 0L
                kickStartUntilMs = now + 300L
                return
            }
            val prompt = if (lastLanguage.startsWith("de")) {
                "Ich habe dich nicht verstanden."
            } else {
                "I didn't catch that."
            }
            transition(ConversationEvent.RESPONSE_READY)
            speakLocal(prompt, lastLanguage, endAfter = false)
            return
        }
        if (!isMeaningfulTranscript(text)) {
            DebugLog.add(tag, "Discarding low-signal transcript: ${text.take(60)}")
            val now = System.currentTimeMillis()
            stateMachine.force(ConversationState.LISTENING_USER)
            broadcastVoiceState(ConversationState.LISTENING_USER.name)
            vadEngine.reset(now)
            waitingDeadlineMs = 0L
            tailSilenceMs = 0L
            thinkingStartedMs = 0L
            kickStartUntilMs = now + 300L
            return
        }
        broadcastTranscript(text)
        val resolvedLang = LanguageResolver.resolveLanguage(text, lastLanguage)
        lastLanguage = resolvedLang
        if (StopPhraseDetector.isStopPhrase(text)) {
            stopRequested = true
            val response = StopPhraseDetector.stopResponse(resolvedLang)
            transition(ConversationEvent.RESPONSE_READY)
            speakLocal(response, resolvedLang, endAfter = true)
            return
        }
        val deviceToken = TokenStore(this).deviceToken ?: return
        val response = api?.sendCommand(deviceToken, text, resolvedLang)
        if (response?.response?.text != null) {
            val reply = response.response.text
            lastAssistantText = reply
            broadcastAssistantText(reply)
            transition(ConversationEvent.RESPONSE_READY)
            audioRouter.enterSpeakingMode(useBluetooth)
            speakLocal(reply, resolvedLang, endAfter = false)
        } else {
            val fallback = if (resolvedLang.startsWith("de")) {
                when (response?.statusCode) {
                    null, -1 -> "Server nicht erreichbar. Bitte pruefe die Verbindung."
                    in 500..599 -> "Serverfehler (${response.statusCode}). Bitte gleich nochmal versuchen."
                    else -> "Ich habe keine verwertbare Antwort erhalten (${response.statusCode})."
                }
            } else {
                when (response?.statusCode) {
                    null, -1 -> "Server not reachable. Please check the connection."
                    in 500..599 -> "Server error (${response.statusCode}). Please try again."
                    else -> "I did not receive a usable response (${response.statusCode})."
                }
            }
            transition(ConversationEvent.RESPONSE_READY)
            speakLocal(fallback, resolvedLang, endAfter = false)
        }
    }

    private fun isMeaningfulTranscript(text: String): Boolean {
        val cleaned = text.trim().lowercase()
        if (cleaned.length < 3) return false
        if (cleaned.matches(Regex("^[.?!,;:\\-\\s]+$"))) return false
        val tokens = cleaned.split(Regex("\\s+")).filter { it.isNotBlank() }
        if (tokens.isEmpty()) return false
        val alphaChars = cleaned.count { it.isLetter() }
        return alphaChars >= 3
    }

    private fun startVoiceWebSocket(baseUrl: String, deviceToken: String) {
        val voiceUrl = deriveVoiceUrl(baseUrl) ?: return
        voiceWsSession?.stop()
        voiceWsSession = VoiceWsSession(
            voiceUrl = voiceUrl,
            deviceToken = deviceToken,
            onReady = {
                DebugLog.add(tag, "Voice WS ready")
                Log.i(tag, "Voice WS ready")
            },
            onState = { state ->
                broadcastVoiceState(state)
            },
            onTranscript = { transcript, _isFinal, language ->
                if (transcript.isNotBlank()) {
                    broadcastTranscript(transcript)
                }
                if (!language.isNullOrBlank()) {
                    lastLanguage = language
                }
            },
            onAssistantText = { assistantText, language ->
                if (!language.isNullOrBlank()) {
                    lastLanguage = language
                }
                if (assistantText.isNotBlank()) {
                    lastAssistantText = assistantText
                    broadcastAssistantText(assistantText)
                    transition(ConversationEvent.RESPONSE_READY)
                    audioRouter.enterSpeakingMode(useBluetooth)
                    speakLocal(assistantText, lastLanguage, endAfter = false)
                }
            },
            onAudioPolicy = { policy ->
                when (policy.lowercase()) {
                    "duck" -> audioRouter.setPlaybackDucking(true)
                    "normal" -> audioRouter.setPlaybackDucking(false)
                }
            },
            onEnd = {
                DebugLog.add(tag, "Voice WS ended")
                Log.i(tag, "Voice WS ended")
            },
        )
        voiceWsSession?.start()
    }

    private fun detectBargeIn(frame: ByteArray): Boolean {
        var total = 0.0
        var count = 0
        var i = 0
        while (i < frame.size - 1) {
            val sample = ((frame[i + 1].toInt() shl 8) or (frame[i].toInt() and 0xFF)).toShort()
            total += kotlin.math.abs(sample.toInt())
            count += 1
            i += 2
        }
        val energy = if (count == 0) 0.0 else total / count
        return energy > 1200.0
    }

    private fun pcmEnergy(pcm: ByteArray): Double {
        if (pcm.isEmpty()) return 0.0
        var total = 0.0
        var count = 0
        var i = 0
        while (i < pcm.size - 1) {
            val sample = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xFF)).toShort()
            total += kotlin.math.abs(sample.toInt())
            count += 1
            i += 2
        }
        return if (count == 0) 0.0 else total / count
    }

    private fun initLocalTts() {
        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                ttsReady = true
                val store = TokenStore(this)
                tts?.setSpeechRate(store.ttsSpeechRate ?: 1.0f)
                tts?.setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
                store.ttsVoiceName?.let { name ->
                    val voice = tts?.voices?.firstOrNull { it.name == name }
                    if (voice != null) {
                        tts?.voice = voice
                    }
                }
                tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {
                    }

                    override fun onDone(utteranceId: String?) {
                        handleTtsDone()
                    }

                    override fun onError(utteranceId: String?) {
                        handleTtsDone()
                    }
                })
                pendingSpeakText?.let {
                    speakLocal(it, lastLanguage, endAfter = false)
                    pendingSpeakText = null
                }
            }
        }
    }

        private fun handleTtsDone() {
        if (ttsStopAfterSentence) {
            ttsQueue.clear()
            ttsStopAfterSentence = false
        }
        if (ttsQueue.isNotEmpty()) {
            speakNextSentence(flush = false)
            return
        }
        voiceWsSession?.notifyLocalTtsEnd()
        audioRouter.setPlaybackDucking(false)
        if (stopRequested) {
            stopConversation()
            return
        }
        transition(ConversationEvent.TTS_DONE)
        audioRouter.enterConversationMode(useBluetooth)
        val now = System.currentTimeMillis()
        waitingDeadlineMs = now + 60000L
                tailSilenceMs = 0L
        kickStartUntilMs = now + 300L
    }

    private fun sanitizeTtsText(input: String, language: String): String {
        var t = input
        if (language.startsWith("de")) {
            t = t.replace(Regex("(?i)\\bz\\s*\\.?\\s*b\\s*\\.?", RegexOption.IGNORE_CASE), "zum Beispiel")
            t = t.replace(Regex("\\bu\\.\\s*a\\.\\b", RegexOption.IGNORE_CASE), "unter anderem")
            t = t.replace(Regex("\\bbzw\\.\\b", RegexOption.IGNORE_CASE), "beziehungsweise")
            t = t.replace(Regex("\\bca\\.\\b", RegexOption.IGNORE_CASE), "circa")
            t = t.replace(Regex("\\betc\\.\\b", RegexOption.IGNORE_CASE), "et cetera")
            t = t.replace(Regex("\\bi\\.\\s*d\\.\\s*R\\.\\b", RegexOption.IGNORE_CASE), "in der Regel")
            t = t.replace(Regex("\\bd\\.\\s*h\\.\\b", RegexOption.IGNORE_CASE), "das heisst")
            t = t.replace(Regex("\\bggf\\.\\b", RegexOption.IGNORE_CASE), "gegebenenfalls")
        } else {
            t = t.replace(Regex("\\be\\.\\s*g\\.\\b", RegexOption.IGNORE_CASE), "for example")
            t = t.replace(Regex("\\bi\\.\\s*e\\.\\b", RegexOption.IGNORE_CASE), "that is")
            t = t.replace(Regex("\\bvs\\.\\b", RegexOption.IGNORE_CASE), "versus")
            t = t.replace(Regex("\\bapprox\\.\\b", RegexOption.IGNORE_CASE), "approximately")
            t = t.replace(Regex("\\betc\\.\\b", RegexOption.IGNORE_CASE), "et cetera")
        }
        return t
    }
    private fun speakLocal(text: String, language: String, endAfter: Boolean) {
        if (!ttsReady) {
            pendingSpeakText = text
            return
        }
        ttsStopAfterSentence = false
        val clean = sanitizeTtsText(text.trim(), language)
        if (clean.isBlank()) return
        if (endAfter) {
            stopRequested = true
        }
        lastAssistantText = clean
        setTtsLanguage(language)
        ttsQueue.clear()
        ttsQueue.addAll(TextSplitter.splitSentences(clean))
        voiceWsSession?.notifyLocalTtsStart()
        audioRouter.setPlaybackDucking(true)
        speakNextSentence(flush = true)
    }

    private fun speakNextSentence(flush: Boolean) {
        if (ttsQueue.isEmpty()) return
        val sentence = ttsQueue.removeFirst()
        val utteranceId = UUID.randomUUID().toString()
        val queueMode = if (flush) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD
        tts?.speak(sentence, queueMode, null, utteranceId)
    }

    private fun setTtsLanguage(language: String) {
        val locale = when (language.lowercase().split("-", limit = 2)[0]) {
            "en" -> Locale.US
            else -> Locale.GERMAN
        }
        tts?.language = locale
    }

    private fun buildNotification(text: String): Notification {
        val intent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        val pendingIntent = PendingIntent.getActivity(
            this,
            0,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("Jarvis Conversation")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentIntent(pendingIntent)
            .setOngoing(true)
            .build()
    }

    private fun updateNotification(text: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager?.notify(NOTIFICATION_ID, buildNotification(text))
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Jarvis Conversation",
                NotificationManager.IMPORTANCE_HIGH,
            )
            val manager = getSystemService(NotificationManager::class.java)
            manager?.createNotificationChannel(channel)
        }
    }

    private fun broadcastVoiceState(state: String) {
        val intent = Intent(ACTION_VOICE_STATE).apply {
            setPackage(packageName)
            putExtra(EXTRA_VOICE_STATE, state)
        }
        sendBroadcast(intent)
    }

    private fun broadcastTranscript(text: String) {
        val intent = Intent(ACTION_VOICE_TRANSCRIPT).apply {
            setPackage(packageName)
            putExtra(EXTRA_TRANSCRIPT, text)
        }
        sendBroadcast(intent)
    }

    private fun broadcastAssistantText(text: String) {
        val intent = Intent(ACTION_VOICE_ASSISTANT).apply {
            setPackage(packageName)
            putExtra(EXTRA_ASSISTANT_TEXT, text)
        }
        sendBroadcast(intent)
    }

    private fun deriveVoiceUrl(baseUrl: String?): String? {
        if (baseUrl.isNullOrBlank()) return null
        val trimmed = baseUrl.trim().removeSuffix("/")
        val wsBase = when {
            trimmed.startsWith("https://") -> "wss://${trimmed.removePrefix("https://")}"
            trimmed.startsWith("http://") -> "ws://${trimmed.removePrefix("http://")}"
            else -> "ws://$trimmed"
        }
        val withPort = if (wsBase.contains(":8000")) wsBase.replace(":8000", ":7000") else wsBase
        return if (withPort.endsWith("/ws/voice")) withPort else "$withPort/ws/voice"
    }

    companion object {
        const val ACTION_VOICE_STATE = "com.jarvis.jarvisremote.VOICE_STATE"
        const val ACTION_VOICE_TRANSCRIPT = "com.jarvis.jarvisremote.VOICE_TRANSCRIPT"
        const val ACTION_VOICE_ASSISTANT = "com.jarvis.jarvisremote.VOICE_ASSISTANT"
        const val ACTION_START_PTT = "com.jarvis.jarvisremote.START_PTT"
        const val ACTION_STOP_CONVERSATION = "com.jarvis.jarvisremote.STOP_CONVERSATION"
        const val EXTRA_VOICE_STATE = "extra_voice_state"
        const val EXTRA_TRANSCRIPT = "extra_transcript"
        const val EXTRA_ASSISTANT_TEXT = "extra_assistant_text"
        private const val CHANNEL_ID = "jarvis_conversation"
        private const val NOTIFICATION_ID = 1011
    }
}












































