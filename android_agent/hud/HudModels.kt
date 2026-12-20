package com.jarvis.agent.hud

import org.json.JSONArray
import org.json.JSONObject

/**
 * Voice-selectable HUD operating modes matching brain/hud_formatter.py.
 */
enum class HudMode(val wireValue: String, val label: String) {
    LIVE_SUBTITLES("live_subtitles", "LIVE SUBTITLES"),
    WORKBENCH_GUIDE("workbench_guide", "WORKBENCH GUIDE"),
    MINIMAL_ALERT("minimal_alert", "MINIMAL ALERT");

    companion object {
        fun fromWire(value: String?): HudMode {
            val normalized = (value ?: "").trim().lowercase()
            return values().firstOrNull { it.wireValue == normalized } ?: LIVE_SUBTITLES
        }
    }
}

/**
 * Semantic display card kinds emitted over /ws/hud.
 */
enum class HudCardKind(val wireValue: String) {
    REPLY("reply"),
    SUBTITLE("subtitle"),
    GUIDE("guide"),
    ALERT("alert"),
    STATUS("status"),
    BLANK("blank");

    companion object {
        fun fromWire(value: String?): HudCardKind {
            val normalized = (value ?: "").trim().lowercase()
            return values().firstOrNull { it.wireValue == normalized } ?: REPLY
        }
    }
}

/**
 * Ultra-compact 3-line display frame (max 28 chars per line).
 */
data class HudCard(
    val cardId: String,
    val mode: HudMode,
    val kind: HudCardKind,
    val lines: List<String>,
    val language: String = "en",
    val priority: String = "normal",
    val isUrgent: Boolean = false,
    val isBlank: Boolean = false,
    val source: String = "system",
    val stepIndex: Int? = null,
    val stepTotal: Int? = null,
    val guideTitle: String = "",
    val guideCompleted: Boolean = false,
    val ttlSeconds: Double? = null,
    val timestamp: String = ""
) {
    /**
     * Enforces smart-glasses micro-display constraints defensively on the client.
     */
    fun clampedLines(): List<String> {
        if (isBlank) return emptyList()
        return lines.take(MAX_LINES).map { line ->
            if (line.length <= MAX_CHARS_PER_LINE) line
            else line.take(MAX_CHARS_PER_LINE - 1).trimEnd() + "…"
        }
    }

    fun toJson(): JSONObject = JSONObject().apply {
        put("card_id", cardId)
        put("mode", mode.wireValue)
        put("kind", kind.wireValue)
        put("lines", JSONArray(clampedLines()))
        put("language", language)
        put("priority", priority)
        put("is_urgent", isUrgent)
        put("is_blank", isBlank)
        put("source", source)
        if (stepIndex != null) put("step_index", stepIndex)
        if (stepTotal != null) put("step_total", stepTotal)
        put("guide_title", guideTitle)
        put("guide_completed", guideCompleted)
        if (ttlSeconds != null) put("ttl_seconds", ttlSeconds)
        put("timestamp", timestamp)
    }

    companion object {
        const val MAX_LINES = 3
        const val MAX_CHARS_PER_LINE = 28

        fun blank(mode: HudMode = HudMode.MINIMAL_ALERT): HudCard = HudCard(
            cardId = "blank",
            mode = mode,
            kind = HudCardKind.BLANK,
            lines = emptyList(),
            isBlank = true,
            source = "system"
        )

        fun fromJson(obj: JSONObject): HudCard {
            val rawLines = obj.optJSONArray("lines") ?: JSONArray()
            val parsedLines = mutableListOf<String>()
            for (i in 0 until rawLines.length()) {
                parsedLines.add(rawLines.optString(i, ""))
            }
            val kind = HudCardKind.fromWire(obj.optString("kind", "reply"))
            val isBlank = obj.optBoolean("is_blank", kind == HudCardKind.BLANK || parsedLines.isEmpty())
            val ttl = if (obj.has("ttl_seconds") && !obj.isNull("ttl_seconds")) {
                obj.optDouble("ttl_seconds")
            } else {
                null
            }
            return HudCard(
                cardId = obj.optString("card_id", ""),
                mode = HudMode.fromWire(obj.optString("mode", "live_subtitles")),
                kind = kind,
                lines = parsedLines,
                language = obj.optString("language", "en"),
                priority = obj.optString("priority", "normal"),
                isUrgent = obj.optBoolean("is_urgent", false),
                isBlank = isBlank,
                source = obj.optString("source", "system"),
                stepIndex = if (obj.has("step_index") && !obj.isNull("step_index")) obj.optInt("step_index") else null,
                stepTotal = if (obj.has("step_total") && !obj.isNull("step_total")) obj.optInt("step_total") else null,
                guideTitle = obj.optString("guide_title", ""),
                guideCompleted = obj.optBoolean("guide_completed", false),
                ttlSeconds = ttl,
                timestamp = obj.optString("timestamp", "")
            )
        }
    }
}
