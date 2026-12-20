package com.jarvis.agent

import org.json.JSONObject

data class ToolRequest(
    val requestId: String,
    val toolName: String,
    val arguments: JSONObject,
    val safetyLevel: String,
    val confirmed: Boolean,
    val timeoutSeconds: Int
) {
    companion object {
        fun fromJson(payload: JSONObject): ToolRequest = ToolRequest(
            requestId = payload.getString("request_id"),
            toolName = payload.getString("tool_name"),
            arguments = payload.optJSONObject("arguments") ?: JSONObject(),
            safetyLevel = payload.optString("safety_level", "CONFIRM_REQUIRED"),
            confirmed = payload.optBoolean("confirmed", false),
            timeoutSeconds = payload.optInt("timeout_seconds", 30)
        )
    }
}

data class ToolResult(
    val requestId: String,
    val toolName: String,
    val ok: Boolean,
    val output: JSONObject? = null,
    val error: String? = null,
    val deviceId: String = "",
    val durationMs: Double? = null
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("request_id", requestId)
        put("tool_name", toolName)
        put("ok", ok)
        if (output != null) put("output", output) else put("output", JSONObject.NULL)
        if (error != null) put("error", error) else put("error", JSONObject.NULL)
        put("device_id", deviceId)
        if (durationMs != null) put("duration_ms", durationMs)
    }
}
