package com.jarvis.agent.hud

import android.os.Handler
import android.os.Looper
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Authenticated OkHttp WebSocket transport binding JARVIS Brain `/ws/hud`
 * directly to any pluggable [HudDisplayAdapter] (`PhoneHudSimulator` or `BleGlassesStub`).
 */
class HudWebSocketClient(
    private val hudWsUrl: String,
    private val authToken: String,
    private val adapter: HudDisplayAdapter,
    private val onStatusChange: (String) -> Unit = {}
) {
    private val client = OkHttpClient.Builder()
        .pingInterval(25, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    private val handler = Handler(Looper.getMainLooper())
    private var socket: WebSocket? = null

    @Volatile
    private var manuallyClosed = false

    fun connect() {
        require(hudWsUrl.isNotBlank()) { "HUD WebSocket URL must not be empty." }
        require(authToken.isNotBlank()) { "Bearer token must not be empty." }
        manuallyClosed = false
        adapter.connect()
        openSocket()
    }

    fun disconnect() {
        manuallyClosed = true
        handler.removeCallbacksAndMessages(null)
        socket?.close(1000, "HUD closed")
        socket = null
        adapter.disconnect()
        onStatusChange("Disconnected")
    }

    fun sendVoiceCommand(text: String) {
        sendJson(
            JSONObject().apply {
                put("type", "voice_command")
                put("text", text)
            }
        )
    }

    fun sendSetMode(mode: HudMode) {
        sendJson(
            JSONObject().apply {
                put("type", "set_mode")
                put("mode", mode.wireValue)
            }
        )
    }

    fun sendNextStep() {
        sendJson(JSONObject().apply { put("type", "next_step") })
    }

    fun sendPrevStep() {
        sendJson(JSONObject().apply { put("type", "prev_step") })
    }

    fun sendClearAlert() {
        sendJson(JSONObject().apply { put("type", "clear_alert") })
    }

    private fun sendJson(payload: JSONObject) {
        socket?.send(payload.toString())
    }

    private fun openSocket() {
        onStatusChange("Connecting to $hudWsUrl...")
        val request = Request.Builder()
            .url(hudWsUrl)
            .addHeader("Authorization", "Bearer $authToken")
            .build()

        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onStatusChange("Connected (${adapter.adapterName})")
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val envelope = JSONObject(text)
                    when (envelope.optString("type")) {
                        "hud_snapshot" -> {
                            val payload = envelope.optJSONObject("payload") ?: return
                            val cardJson = payload.optJSONObject("card") ?: return
                            adapter.render(HudCard.fromJson(cardJson))
                        }
                        "hud_card" -> {
                            val payload = envelope.optJSONObject("payload") ?: return
                            adapter.render(HudCard.fromJson(payload))
                        }
                        "error" -> {
                            val err = envelope.optString("error", "Unknown HUD error")
                            onStatusChange("Error: $err")
                        }
                    }
                } catch (exc: Exception) {
                    onStatusChange("Protocol error: ${exc.message}")
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                onStatusChange("Disconnected: ${t.message}")
                if (!manuallyClosed) {
                    handler.postDelayed({ openSocket() }, 4000L)
                }
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                onStatusChange("Closed ($code): $reason")
                if (!manuallyClosed) {
                    handler.postDelayed({ openSocket() }, 4000L)
                }
            }
        })
    }
}
