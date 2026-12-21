package com.jarvis.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisAudioRecorderTest {

    @Test
    fun vad_waitsThroughShortPausesAndStopsAfterConfiguredTimeout() {
        val vad = SilenceVadTracker(
            sampleRate = 16000,
            silenceTimeoutMs = 2500L,
            maxDurationMs = 60_000L,
            minSpeechMs = 160L,
            rmsThreshold = 420.0
        )

        // Initial tiny click (< 160ms) ignored
        assertFalse(vad.feedRms(1800.0, 80L))
        assertFalse(vad.speechDetected)

        // Speech starts (240ms total)
        assertFalse(vad.feedRms(2000.0, 160L))
        assertTrue(vad.speechDetected)

        // Short 1.5s thinking pause must NOT cut off when timeout is 2.5s
        assertFalse(vad.feedRms(50.0, 1500L))
        assertTrue(vad.speechDetected)

        // User resumes speaking -> resets trailing silence
        assertFalse(vad.feedRms(1900.0, 400L))
        assertEquals(0L, vad.trailingSilenceMs)

        // Final silence of 2.5s stops cleanly
        assertTrue(vad.feedRms(40.0, 2500L))
    }

    @Test
    fun wavHeader_isValidRiffWave() {
        val pcm = ByteArray(3200) // 100ms mono 16kHz PCM16
        val wav = SilenceVadTracker.pcm16ToWavBytes(pcm, sampleRate = 16000, channels = 1)
        assertEquals(44 + pcm.size, wav.size)
        assertEquals("RIFF", String(wav, 0, 4, Charsets.US_ASCII))
        assertEquals("WAVE", String(wav, 8, 4, Charsets.US_ASCII))
        assertEquals("data", String(wav, 36, 4, Charsets.US_ASCII))
    }
}
