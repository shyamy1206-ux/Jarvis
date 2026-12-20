package com.jarvis.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class JarvisPairingAndApiTest {

    @Test
    fun normalizeHttpBaseSupportsWifiTailscaleAndWsUrls() {
        assertEquals(
            "http://192.168.1.42:8000",
            JarvisEndpoints.normalizeHttpBase("http://192.168.1.42:8000/")
        )
        assertEquals(
            "https://jarvis-pc.tail1234.ts.net",
            JarvisEndpoints.normalizeHttpBase("https://jarvis-pc.tail1234.ts.net/ws/agent")
        )
        assertEquals(
            "ws://192.168.1.42:8000/ws/agent",
            JarvisEndpoints.buildAgentWsUrl("http://192.168.1.42:8000")
        )
        assertEquals(
            "wss://jarvis-pc.tail1234.ts.net/ws/vision",
            JarvisEndpoints.buildVisionWsUrl("https://jarvis-pc.tail1234.ts.net")
        )
    }

    @Test
    fun parsePairingQrPayloadExtractsUrlAndToken() {
        val raw = """{"type":"jarvis_pair","v":1,"url":"http://192.168.0.15:8000","token":"tok_abc123","name":"V-Laptop"}"""
        val parsed = JarvisEndpoints.parsePairingQrPayload(raw)
        assertNotNull(parsed)
        assertEquals("http://192.168.0.15:8000", parsed?.serverUrl)
        assertEquals("ws://192.168.0.15:8000/ws/agent", parsed?.wsUrl)
        assertEquals("tok_abc123", parsed?.authToken)
        assertEquals("V-Laptop", parsed?.deviceName)
    }

    @Test
    fun parsePairingQrPayloadRejectsInvalidOrMissingToken() {
        assertNull(JarvisEndpoints.parsePairingQrPayload("not-json"))
        assertNull(JarvisEndpoints.parsePairingQrPayload("""{"url":"http://192.168.0.15:8000","token":""}"""))
    }
}
