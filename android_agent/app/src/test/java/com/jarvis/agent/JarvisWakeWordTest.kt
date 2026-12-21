package com.jarvis.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisWakeWordTest {

    @Test
    fun matcher_handlesSingleWordAndOneBreathAndIgnoresNoise() {
        assertEquals(false to "", JarvisWakeWordMatcher.extractCommand("open chrome"))
        assertEquals(false to "", JarvisWakeWordMatcher.extractCommand("jarvisly done"))
        assertEquals(false to "", JarvisWakeWordMatcher.extractCommand("today my friend mentioned jarvis briefly"))
        assertEquals(true to "", JarvisWakeWordMatcher.extractCommand("Jarvis"))
        assertEquals(true to "", JarvisWakeWordMatcher.extractCommand("JARVIS!"))
        assertEquals(true to "what time is it?", JarvisWakeWordMatcher.extractCommand("Jarvis, what time is it?"))
        assertEquals(true to "open YouTube", JarvisWakeWordMatcher.extractCommand("Hey Jarvis open YouTube"))
    }

    @Test
    fun stateMachine_fullLifecycleWithEchoGuard() {
        val sm = JarvisWakeWordStateMachine(echoCooldownMs = 500L, silenceTimeoutMs = 1300L, initialEnabled = true)
        assertEquals(JarvisWakeState.WAITING, sm.state)
        assertEquals("LISTENING FOR \"JARVIS\"", sm.state.statusLabel)

        // Unrelated speech ignored
        assertEquals(WakeAction.Ignore, sm.handleTranscript("hello world", 1000L))
        assertEquals(JarvisWakeState.WAITING, sm.state)

        // Pause style: "Jarvis" -> LISTENING...
        assertEquals(WakeAction.AwaitCommand, sm.handleTranscript("Jarvis", 2000L))
        assertEquals(JarvisWakeState.LISTENING, sm.state)
        assertEquals("LISTENING...", sm.state.statusLabel)

        // Follow-up command -> THINKING...
        assertEquals(WakeAction.DispatchText("open WhatsApp"), sm.handleTranscript("open WhatsApp", 3200L))
        assertEquals(JarvisWakeState.THINKING, sm.state)

        // Echo guard while speaking
        assertEquals(JarvisWakeState.SPEAKING, sm.onSpeakingStarted())
        assertTrue(sm.isEchoGuarded(4000L))
        assertEquals(WakeAction.Ignore, sm.handleTranscript("Jarvis, turn off wifi", 4100L))

        // Still guarded within 500ms cooldown after playback ends
        sm.onSpeakingFinished(5000L)
        assertTrue(sm.isEchoGuarded(5200L))
        assertEquals(WakeAction.Ignore, sm.handleTranscript("Jarvis", 5200L))

        // Resumes WAITING after 500ms cooldown
        assertEquals(JarvisWakeState.WAITING, sm.pollEchoResume(5550L))
        assertFalse(sm.isEchoGuarded(5550L))

        // One-breath command strips leading "Jarvis"
        assertEquals(
            WakeAction.DispatchText("open Notepad"),
            sm.handleTranscript("Jarvis, open Notepad", 6000L)
        )
        assertEquals(JarvisWakeState.THINKING, sm.state)

        // Disabled -> MIC PAUSED
        assertEquals(JarvisWakeState.PAUSED, sm.setEnabled(false))
        assertEquals("MIC PAUSED", sm.state.statusLabel)
        assertEquals(WakeAction.Ignore, sm.handleTranscript("Jarvis, open Chrome", 7000L))
    }
}
