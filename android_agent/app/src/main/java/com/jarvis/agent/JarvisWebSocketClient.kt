package com.jarvis.agent

import android.os.Build
import android.os.Handler
import android.os.Looper
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Persistent OkHttp WebSocket client connecting Android Agent to JARVIS Brain over Tailscale.
 */
class JarvisWebSocketClient(
    private val wsUrl: String,
    private val authToken: String,
    private val deviceId: String,
    private val executor: AndroidActionExecutor,
    private val onStatusChange: (String) -> Unit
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
        require(wsUrl.isNotBlank()) { "WebSocket URL must not be empty." }
        require(authToken.isNotBlank()) { "Bearer token must not be empty." }
        manuallyClosed = false
        openSocket()
    }

    fun disconnect() {
        manuallyClosed = true
        handler.removeCallbacksAndMessages(null)
        socket?.close(1000, "User disconnected")
        socket = null
        onStatusChange("Disconnected")
    }

    /**
     * Send a sanitized plain-text notification event to JARVIS Brain.
     * Callers must strip PendingIntents and sensitive apps/content beforehand.
     */
    fun sendNotificationEvent(payload: JSONObject): Boolean {
        val ws = socket ?: return false
        val safePayload = JSONObject().apply {
            put("app_name", payload.optString("app_name", ""))
            put("title", payload.optString("title", ""))
            put("short_snippet", payload.optString("short_snippet", ""))
            put("timestamp", payload.optLong("timestamp", System.currentTimeMillis()))
        }
        val frame = JSONObject().apply {
            put("type", "notification_event")
            put("payload", safePayload)
        }
        return ws.send(frame.toString())
    }

    private fun openSocket() {
        onStatusChange("Connecting to $wsUrl...")
        val request = Request.Builder()
            .url(wsUrl)
            .addHeader("Authorization", "Bearer $authToken")
            .build()

        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onStatusChange("Connected as $deviceId")
                val registerPayload = JSONObject().apply {
                    put("device_id", deviceId)
                    put("device_type", "android")
                    put("hostname", Build.MODEL)
                    put("os_version", "Android ${Build.VERSION.RELEASE}")
                    put(
                        "capabilities",
                        JSONArray(listOf("intents", "accessibility", "sms", "call", "upi"))
                    )
                }
                val frame = JSONObject().apply {
                    put("type", "register")
                    put("payload", registerPayload)
                }
                webSocket.send(frame.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    val frame = JSONObject(text)
                    when (frame.optString("type")) {
                        "tool_request" -> {
                            val req = ToolRequest.fromJson(frame.getJSONObject("payload"))
                            val result = executor.execute(req)
                            val outFrame = JSONObject().apply {
                                put("type", "tool_result")
                                put("payload", result.toJson())
                            }
                            webSocket.send(outFrame.toString())
                        }
                        "registered" -> onStatusChange("Registered as $deviceId")
                        "error" -> {
                            val msg = frame.optJSONObject("payload")?.optString("error") ?: "Unknown error"
                            onStatusChange("Brain error: $msg")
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
