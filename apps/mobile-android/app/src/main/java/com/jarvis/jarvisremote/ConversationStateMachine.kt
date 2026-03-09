package com.jarvis.jarvisremote

enum class ConversationState {
    IDLE,
    LISTENING_USER,
    THINKING,
    SPEAKING,
}

enum class ConversationEvent {
    START,
    SPEECH_END,
    RESPONSE_READY,
    TTS_DONE,
    TIMEOUT,
    STOP,
}

class ConversationStateMachine(initial: ConversationState = ConversationState.IDLE) {
    var state: ConversationState = initial
        private set

    fun transition(event: ConversationEvent): ConversationState {
        state = when (state) {
            ConversationState.IDLE -> when (event) {
                ConversationEvent.START -> ConversationState.LISTENING_USER
                else -> state
            }
            ConversationState.LISTENING_USER -> when (event) {
                ConversationEvent.SPEECH_END -> ConversationState.THINKING
                ConversationEvent.TIMEOUT -> ConversationState.IDLE
                ConversationEvent.STOP -> ConversationState.IDLE
                else -> state
            }
            ConversationState.THINKING -> when (event) {
                ConversationEvent.RESPONSE_READY -> ConversationState.SPEAKING
                ConversationEvent.TIMEOUT -> ConversationState.IDLE
                ConversationEvent.STOP -> ConversationState.IDLE
                else -> state
            }
            ConversationState.SPEAKING -> when (event) {
                ConversationEvent.TTS_DONE -> ConversationState.LISTENING_USER
                ConversationEvent.STOP -> ConversationState.IDLE
                else -> state
            }
        }
        return state
    }

    fun force(state: ConversationState) {
        this.state = state
    }
}