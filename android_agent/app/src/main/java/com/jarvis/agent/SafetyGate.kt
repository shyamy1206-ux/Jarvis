package com.jarvis.agent

/**
 * Defense-in-depth safety gate mirrored locally on Android.
 * Sensitive actions are rejected unless confirmed=true from Brain.
 */
object SafetyGate {
    private val alwaysConfirmTools = setOf(
        "android_tap_text",
        "android_send_sms",
        "android_send_whatsapp",
        "android_place_call",
        "android_upi_payment",
        "send_sms_message",
        "send_whatsapp_message",
        "call_contact"
    )

    fun isAllowed(request: ToolRequest): Pair<Boolean, String?> {
        if (request.toolName in alwaysConfirmTools && !request.confirmed) {
            return false to "Blocked '${request.toolName}': requires explicit user confirmation."
        }
        if (request.safetyLevel == "CONFIRM_REQUIRED" && !request.confirmed) {
            return false to "Blocked '${request.toolName}': CONFIRM_REQUIRED without confirmed=true."
        }
        return true to null
    }
}
