package com.jarvis.jarvisremote

data class ConversationConfig(
    val baseSilenceMs: Int = 650,
    val minSilenceMs: Int = 450,
    val maxSilenceMs: Int = 1100,
    val maxListenMs: Int = 15_000,
    val minListenMs: Int = 700,
    val minSpeechMs: Int = 350,
    val minUtteranceMs: Int = 800,
    val silenceWarmupMs: Int = 1000,
    val waitMinMs: Int = 20_000,
    val waitMaxMs: Int = 30_000,
    val promptWaitMs: Int = 6_000,
    val prebufferMs: Int = 800,
)
