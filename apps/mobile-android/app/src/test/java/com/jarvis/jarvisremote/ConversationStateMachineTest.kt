package com.jarvis.jarvisremote

import org.junit.Assert.assertEquals
import org.junit.Test

class ConversationStateMachineTest {
    @Test
    fun `basic conversation transitions`() {
        val sm = ConversationStateMachine()
        assertEquals(ConversationState.IDLE, sm.state)
        sm.transition(ConversationEvent.START)
        assertEquals(ConversationState.LISTENING_USER, sm.state)
        sm.transition(ConversationEvent.SPEECH_END)
        assertEquals(ConversationState.THINKING, sm.state)
        sm.transition(ConversationEvent.RESPONSE_READY)
        assertEquals(ConversationState.SPEAKING, sm.state)
        sm.transition(ConversationEvent.TTS_DONE)
        assertEquals(ConversationState.LISTENING_USER, sm.state)
    }

    @Test
    fun `speaking ignores unsupported speech start style event`() {
        val sm = ConversationStateMachine()
        sm.force(ConversationState.SPEAKING)
        sm.transition(ConversationEvent.START)
        assertEquals(ConversationState.SPEAKING, sm.state)
    }
}
