package com.jarvis.agent

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.provider.AlarmClock
import android.provider.ContactsContract
import android.provider.Settings
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject

data class ContactMatch(
    val displayName: String,
    val phoneNumber: String
)

data class PendingPhoneAction(
    val action: String,
    val recipient: String,
    val message: String = ""
)

sealed class PhoneActionOutcome {
    data class Executed(
        val spokenMessage: String,
        val detail: JSONObject = JSONObject(),
        val postedTapNotification: Boolean = false
    ) : PhoneActionOutcome()

    data class NeedsContactsPermission(
        val spokenMessage: String,
        val pendingAction: PendingPhoneAction
    ) : PhoneActionOutcome()

    data class NeedsContactChoice(
        val spokenMessage: String,
        val matches: List<ContactMatch>,
        val pendingAction: PendingPhoneAction
    ) : PhoneActionOutcome()

    data class Failed(
        val spokenMessage: String
    ) : PhoneActionOutcome()
}

/**
 * Pure-Kotlin helper for fast local phone command recognition & phone number normalization.
 * Works immediately on-device even when the Cloud Brain is waking up or temporarily offline.
 */
object LocalPhoneCommandParser {
    val APP_ALIAS_TO_PACKAGE: Map<String, List<String>> = mapOf(
        "yt" to listOf("com.google.android.youtube"),
        "you tube" to listOf("com.google.android.youtube"),
        "youtube" to listOf("com.google.android.youtube"),
        "wa" to listOf("com.whatsapp", "com.whatsapp.w4b"),
        "whats app" to listOf("com.whatsapp", "com.whatsapp.w4b"),
        "whatsapp" to listOf("com.whatsapp", "com.whatsapp.w4b"),
        "insta" to listOf("com.instagram.android"),
        "ig" to listOf("com.instagram.android"),
        "instagram" to listOf("com.instagram.android"),
        "chrome" to listOf("com.android.chrome"),
        "google chrome" to listOf("com.android.chrome"),
        "browser" to listOf("com.android.chrome"),
        "maps" to listOf("com.google.android.apps.maps"),
        "gmaps" to listOf("com.google.android.apps.maps"),
        "google maps" to listOf("com.google.android.apps.maps"),
        "spotify" to listOf("com.spotify.music"),
        "gmail" to listOf("com.google.android.gm"),
        "mail" to listOf("com.google.android.gm"),
        "settings" to listOf("com.android.settings"),
        "camera" to listOf("com.android.camera2", "com.google.android.GoogleCamera", "com.sec.android.app.camera"),
        "cam" to listOf("com.android.camera2", "com.google.android.GoogleCamera", "com.sec.android.app.camera"),
        "calculator" to listOf("com.google.android.calculator", "com.android.calculator2", "com.sec.android.app.popupcalculator"),
        "calc" to listOf("com.google.android.calculator", "com.android.calculator2", "com.sec.android.app.popupcalculator"),
        "clock" to listOf("com.google.android.deskclock", "com.android.deskclock", "com.sec.android.app.clockpackage"),
        "alarm" to listOf("com.google.android.deskclock", "com.android.deskclock", "com.sec.android.app.clockpackage"),
        "messages" to listOf("com.google.android.apps.messaging", "com.samsung.android.messaging"),
        "sms" to listOf("com.google.android.apps.messaging", "com.samsung.android.messaging"),
        "phone" to listOf("com.google.android.dialer", "com.samsung.android.dialer"),
        "dialer" to listOf("com.google.android.dialer", "com.samsung.android.dialer")
    )

    val DISPLAY_NAMES: Map<String, String> = mapOf(
        "yt" to "YouTube",
        "you tube" to "YouTube",
        "youtube" to "YouTube",
        "wa" to "WhatsApp",
        "whats app" to "WhatsApp",
        "whatsapp" to "WhatsApp",
        "insta" to "Instagram",
        "ig" to "Instagram",
        "instagram" to "Instagram",
        "chrome" to "Chrome",
        "google chrome" to "Chrome",
        "browser" to "Chrome",
        "maps" to "Maps",
        "gmaps" to "Maps",
        "google maps" to "Maps",
        "spotify" to "Spotify",
        "gmail" to "Gmail",
        "settings" to "Settings",
        "camera" to "Camera",
        "cam" to "Camera",
        "calculator" to "Calculator",
        "calc" to "Calculator",
        "clock" to "Clock",
        "messages" to "Messages",
        "sms" to "Messages",
        "phone" to "Phone",
        "dialer" to "Phone"
    )

    private val EXPLICIT_LAPTOP_REGEX = Regex(
        """\b(?:on|in)\s+(?:my\s+|the\s+)?(?:laptop|pc|windows|computer|desktop)\b""",
        RegexOption.IGNORE_CASE
    )
    private val OPEN_APP_REGEX = Regex(
        """^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+|app\s+)?(.+?)\s*[.!?]*$""",
        RegexOption.IGNORE_CASE
    )
    private val YT_SEARCH_REGEXES = listOf(
        Regex(
            """^(?:please\s+)?(?:search|find|look\s+up|play)\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+(?:youtube|yt|you\s+tube)\s*[.!?]*$""",
            RegexOption.IGNORE_CASE
        ),
        Regex(
            """^(?:please\s+)?(?:search\s+)?(?:youtube|yt|you\s+tube)\s+(?:for|search)\s+(.+?)\s*[.!?]*$""",
            RegexOption.IGNORE_CASE
        ),
        Regex(
            """^(?:please\s+)?(?:youtube|yt)\s+search\s+(.+?)\s*[.!?]*$""",
            RegexOption.IGNORE_CASE
        )
    )

    private val DESKTOP_ONLY = setOf(
        "notepad", "vscode", "vs code", "code", "powershell", "terminal",
        "cmd", "command prompt", "explorer", "file explorer", "task manager",
        "paint", "word", "excel", "powerpoint", "obsidian"
    )

    /**
     * Parses obvious instant commands (`open yt`, `open whatsapp`, `open chrome`, `search X on youtube`, etc.).
     * Returns a structured JSON action payload (`{"device":"android","action":...}`) or null.
     */
    fun parseInstantAction(rawText: String): JSONObject? {
        val text = rawText.trim()
        if (text.isEmpty() || EXPLICIT_LAPTOP_REGEX.containsMatchIn(text)) return null

        for (regex in YT_SEARCH_REGEXES) {
            regex.matchEntire(text)?.let { match ->
                val query = match.groupValues[1].trim().trim('"', '\'')
                if (query.isNotEmpty()) {
                    return JSONObject()
                        .put("device", "android")
                        .put("action", "youtube_search")
                        .put("query", query)
                }
            }
        }

        OPEN_APP_REGEX.matchEntire(text)?.let { match ->
            val rawApp = match.groupValues[1].trim()
                .replace(Regex("""\s+(?:on|in)\s+(?:my\s+|the\s+)?(?:phone|android|mobile)\s*$""", RegexOption.IGNORE_CASE), "")
                .replace(Regex("""\s+"""), " ")
                .lowercase()
                .trim('.', '!', '?')
            if (rawApp.isNotEmpty() && rawApp !in DESKTOP_ONLY && rawApp in APP_ALIAS_TO_PACKAGE) {
                return JSONObject()
                    .put("device", "android")
                    .put("action", "open_phone_app")
                    .put("app", rawApp)
            }
        }

        return null
    }

    /**
     * Normalizes phone numbers for WhatsApp:
     * - Strips non-digit characters.
     * - If 10 digits (Indian mobile number without country code), prepends "91".
     * - If 11 digits starting with "0", replaces leading "0" with "91".
     */
    fun normalizeWhatsAppDigits(rawNumber: String): String {
        val digits = rawNumber.replace(Regex("[^0-9]"), "")
        return when {
            digits.length == 10 -> "91$digits"
            digits.length == 11 && digits.startsWith("0") -> "91${digits.substring(1)}"
            else -> digits
        }
    }

    fun looksLikePhoneNumber(value: String): Boolean {
        val digits = value.replace(Regex("[^0-9]"), "")
        val hasLetters = value.any { it.isLetter() }
        return digits.length >= 7 && !hasLetters
    }
}

/**
 * Executes real Android Intents for phone-control actions (`open_phone_app`, `youtube_search`,
 * `send_whatsapp_message`, `send_sms_message`, `call_contact`) without Play Protect restricted permissions.
 *
 * Uses `ACTION_SENDTO` (`smsto:`) for SMS and `ACTION_DIAL` (`tel:`) for calls.
 * When launched from the background on Android 10+ without overlay permission, posts a quick
 * tappable notification so the user can launch the target app in one tap.
 */
class AndroidActionExecutor(
    private val context: Context,
    private val deviceId: String
) {
    companion object {
        const val ACTION_CHANNEL_ID = "jarvis_phone_actions"
        private const val ACTION_NOTIFICATION_BASE_ID = 4200
    }

    fun execute(request: ToolRequest): ToolResult {
        val started = System.nanoTime()
        val (allowed, denyReason) = SafetyGate.isAllowed(request)
        if (!allowed) {
            return ToolResult(
                requestId = request.requestId,
                toolName = request.toolName,
                ok = false,
                error = denyReason,
                deviceId = deviceId,
                durationMs = elapsedMs(started)
            )
        }

        return try {
            val output = when (request.toolName) {
                "android_get_device_status" -> getDeviceStatus()
                "android_open_app", "open_phone_app" -> {
                    val outcome = openAppAction(request.arguments.optString("app"))
                    when (outcome) {
                        is PhoneActionOutcome.Executed -> outcome.detail.put("spoken_message", outcome.spokenMessage)
                        is PhoneActionOutcome.Failed -> throw IllegalStateException(outcome.spokenMessage)
                        else -> JSONObject()
                    }
                }
                "youtube_search" -> {
                    val outcome = youtubeSearchAction(request.arguments.optString("query"))
                    when (outcome) {
                        is PhoneActionOutcome.Executed -> outcome.detail.put("spoken_message", outcome.spokenMessage)
                        is PhoneActionOutcome.Failed -> throw IllegalStateException(outcome.spokenMessage)
                        else -> JSONObject()
                    }
                }
                "android_open_url" -> openUrl(request.arguments.optString("url"))
                "android_set_alarm" -> setAlarm(
                    request.arguments.getInt("hour"),
                    request.arguments.getInt("minute"),
                    request.arguments.optString("label", "JARVIS Alarm")
                )
                "android_global_action" -> globalAction(request.arguments.optString("action"))
                "android_read_screen_text" -> readScreenText()
                "android_tap_text" -> tapText(request.arguments.optString("text"))
                "android_send_sms", "send_sms_message" -> {
                    val recipient = request.arguments.optString("recipient")
                        .ifBlank { request.arguments.optString("phone_number") }
                    val msg = request.arguments.optString("message")
                    val outcome = sendSmsAction(recipient, msg)
                    when (outcome) {
                        is PhoneActionOutcome.Executed -> outcome.detail.put("spoken_message", outcome.spokenMessage)
                        is PhoneActionOutcome.NeedsContactsPermission -> throw IllegalStateException(outcome.spokenMessage)
                        is PhoneActionOutcome.NeedsContactChoice -> throw IllegalStateException(outcome.spokenMessage)
                        is PhoneActionOutcome.Failed -> throw IllegalStateException(outcome.spokenMessage)
                    }
                }
                "android_send_whatsapp", "send_whatsapp_message" -> {
                    val recipient = request.arguments.optString("recipient")
                        .ifBlank { request.arguments.optString("phone_number") }
                    val msg = request.arguments.optString("message")
                    val outcome = sendWhatsAppAction(recipient, msg)
                    when (outcome) {
                        is PhoneActionOutcome.Executed -> outcome.detail.put("spoken_message", outcome.spokenMessage)
                        is PhoneActionOutcome.NeedsContactsPermission -> throw IllegalStateException(outcome.spokenMessage)
                        is PhoneActionOutcome.NeedsContactChoice -> throw IllegalStateException(outcome.spokenMessage)
                        is PhoneActionOutcome.Failed -> throw IllegalStateException(outcome.spokenMessage)
                    }
                }
                "android_place_call", "call_contact" -> {
                    val recipient = request.arguments.optString("recipient")
                        .ifBlank { request.arguments.optString("phone_number") }
                    val outcome = callContactAction(recipient)
                    when (outcome) {
                        is PhoneActionOutcome.Executed -> outcome.detail.put("spoken_message", outcome.spokenMessage)
                        is PhoneActionOutcome.NeedsContactsPermission -> throw IllegalStateException(outcome.spokenMessage)
                        is PhoneActionOutcome.NeedsContactChoice -> throw IllegalStateException(outcome.spokenMessage)
                        is PhoneActionOutcome.Failed -> throw IllegalStateException(outcome.spokenMessage)
                    }
                }
                "android_upi_payment" -> launchUpiPayment(
                    request.arguments.optString("upi_id"),
                    request.arguments.getDouble("amount"),
                    request.arguments.optString("note", "JARVIS Payment")
                )
                else -> throw IllegalArgumentException("Unsupported Android tool '${request.toolName}'.")
            }
            ToolResult(
                requestId = request.requestId,
                toolName = request.toolName,
                ok = true,
                output = output,
                deviceId = deviceId,
                durationMs = elapsedMs(started)
            )
        } catch (exc: Exception) {
            ToolResult(
                requestId = request.requestId,
                toolName = request.toolName,
                ok = false,
                error = exc.message ?: exc::class.java.simpleName,
                deviceId = deviceId,
                durationMs = elapsedMs(started)
            )
        }
    }

    /**
     * Executes a structured client action JSON returned inside the Brain API/WebSocket reply:
     * e.g. `{"device":"android","action":"open_phone_app","app":"youtube"}`.
     */
    fun executeClientAction(actionJson: JSONObject, isAppInForeground: Boolean = true): PhoneActionOutcome {
        val action = actionJson.optString("action").trim().lowercase()
        return when (action) {
            "open_phone_app", "android_open_app" ->
                openAppAction(actionJson.optString("app"), isAppInForeground = isAppInForeground)
            "youtube_search" ->
                youtubeSearchAction(actionJson.optString("query"), isAppInForeground = isAppInForeground)
            "send_whatsapp_message", "android_send_whatsapp" ->
                sendWhatsAppAction(
                    recipient = actionJson.optString("recipient").ifBlank { actionJson.optString("phone_number") },
                    message = actionJson.optString("message"),
                    isAppInForeground = isAppInForeground
                )
            "send_sms_message", "android_send_sms" ->
                sendSmsAction(
                    recipient = actionJson.optString("recipient").ifBlank { actionJson.optString("phone_number") },
                    message = actionJson.optString("message"),
                    isAppInForeground = isAppInForeground
                )
            "call_contact", "android_place_call" ->
                callContactAction(
                    recipient = actionJson.optString("recipient").ifBlank { actionJson.optString("phone_number") },
                    isAppInForeground = isAppInForeground
                )
            else -> PhoneActionOutcome.Failed("Unsupported phone action: $action")
        }
    }

    fun executeResolvedContactAction(
        pending: PendingPhoneAction,
        match: ContactMatch,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        return when (pending.action) {
            "send_whatsapp_message" -> launchWhatsAppDirect(
                displayName = match.displayName,
                phoneNumber = match.phoneNumber,
                message = pending.message,
                isAppInForeground = isAppInForeground
            )
            "send_sms_message" -> launchSmsDirect(
                displayName = match.displayName,
                phoneNumber = match.phoneNumber,
                message = pending.message,
                isAppInForeground = isAppInForeground
            )
            "call_contact" -> launchDialerDirect(
                displayName = match.displayName,
                phoneNumber = match.phoneNumber,
                isAppInForeground = isAppInForeground
            )
            else -> PhoneActionOutcome.Failed("Unsupported pending action: ${pending.action}")
        }
    }

    private fun openAppAction(rawApp: String, isAppInForeground: Boolean = true): PhoneActionOutcome {
        val key = rawApp.trim()
        if (key.isEmpty()) return PhoneActionOutcome.Failed("Which app should I open?")
        val lowerKey = key.lowercase().replace(Regex("\\s+"), " ")
        val pm = context.packageManager

        // 1. Check friendly alias packages first.
        val candidatePackages = LocalPhoneCommandParser.APP_ALIAS_TO_PACKAGE[lowerKey].orEmpty()
        for (pkg in candidatePackages) {
            val intent = pm.getLaunchIntentForPackage(pkg)
            if (intent != null) {
                val label = LocalPhoneCommandParser.DISPLAY_NAMES[lowerKey] ?: getAppLabel(pkg) ?: key
                val posted = launchActivitySafely(intent, "Tap to open $label", "Opening $label", isAppInForeground)
                val spoken = if (posted) {
                    "Tap the notification to open $label."
                } else {
                    "Opening $label."
                }
                return PhoneActionOutcome.Executed(
                    spokenMessage = spoken,
                    detail = JSONObject().put("launched_package", pkg).put("app_label", label),
                    postedTapNotification = posted
                )
            }
        }

        // 2. Direct package name match.
        pm.getLaunchIntentForPackage(key)?.let { directIntent ->
            val label = getAppLabel(key) ?: key
            val posted = launchActivitySafely(directIntent, "Tap to open $label", "Opening $label", isAppInForeground)
            val spoken = if (posted) "Tap the notification to open $label." else "Opening $label."
            return PhoneActionOutcome.Executed(
                spokenMessage = spoken,
                detail = JSONObject().put("launched_package", key).put("app_label", label),
                postedTapNotification = posted
            )
        }

        // 3. Scan installed launcher app labels (exact match first, then partial case-insensitive match).
        val launcherIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = pm.queryIntentActivities(launcherIntent, 0)
        var partialPkg: String? = null
        var partialLabel: String? = null
        for (ri in apps) {
            val label = ri.loadLabel(pm)?.toString()?.trim().orEmpty()
            val pkg = ri.activityInfo?.packageName.orEmpty()
            if (pkg.isEmpty() || label.isEmpty()) continue
            if (label.equals(key, ignoreCase = true)) {
                val intent = pm.getLaunchIntentForPackage(pkg) ?: continue
                val posted = launchActivitySafely(intent, "Tap to open $label", "Opening $label", isAppInForeground)
                val spoken = if (posted) "Tap the notification to open $label." else "Opening $label."
                return PhoneActionOutcome.Executed(
                    spokenMessage = spoken,
                    detail = JSONObject().put("launched_package", pkg).put("app_label", label),
                    postedTapNotification = posted
                )
            }
            if (partialPkg == null && label.contains(key, ignoreCase = true)) {
                partialPkg = pkg
                partialLabel = label
            }
        }

        if (partialPkg != null && partialLabel != null) {
            val intent = pm.getLaunchIntentForPackage(partialPkg)
            if (intent != null) {
                val posted = launchActivitySafely(
                    intent,
                    "Tap to open $partialLabel",
                    "Opening $partialLabel",
                    isAppInForeground
                )
                val spoken = if (posted) "Tap the notification to open $partialLabel." else "Opening $partialLabel."
                return PhoneActionOutcome.Executed(
                    spokenMessage = spoken,
                    detail = JSONObject().put("launched_package", partialPkg).put("app_label", partialLabel),
                    postedTapNotification = posted
                )
            }
        }

        val friendly = LocalPhoneCommandParser.DISPLAY_NAMES[lowerKey] ?: key
        return PhoneActionOutcome.Failed("$friendly doesn't appear to be installed on your phone.")
    }

    private fun youtubeSearchAction(rawQuery: String, isAppInForeground: Boolean = true): PhoneActionOutcome {
        val query = rawQuery.trim()
        if (query.isEmpty()) return PhoneActionOutcome.Failed("What should I search for on YouTube?")
        val encoded = Uri.encode(query)
        val searchUri = Uri.parse("https://www.youtube.com/results?search_query=$encoded")
        val ytIntent = Intent(Intent.ACTION_VIEW, searchUri).apply {
            setPackage("com.google.android.youtube")
        }
        val canOpenYt = ytIntent.resolveActivity(context.packageManager) != null
        val targetIntent = if (canOpenYt) ytIntent else Intent(Intent.ACTION_VIEW, searchUri)
        val posted = launchActivitySafely(
            targetIntent,
            "Tap to search YouTube for $query",
            "Opening YouTube search",
            isAppInForeground
        )
        val spoken = if (posted) {
            "Tap the notification to search YouTube for $query."
        } else {
            "Searching YouTube for $query."
        }
        return PhoneActionOutcome.Executed(
            spokenMessage = spoken,
            detail = JSONObject().put("query", query).put("opened_in_app", canOpenYt),
            postedTapNotification = posted
        )
    }

    private fun sendWhatsAppAction(
        recipient: String,
        message: String,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        val cleanRecipient = recipient.trim()
        val cleanMsg = message.trim()
        if (cleanRecipient.isEmpty() || cleanMsg.isEmpty()) {
            return PhoneActionOutcome.Failed("I need both a contact name or number and a message for WhatsApp.")
        }
        if (LocalPhoneCommandParser.looksLikePhoneNumber(cleanRecipient)) {
            return launchWhatsAppDirect(cleanRecipient, cleanRecipient, cleanMsg, isAppInForeground)
        }
        if (!hasContactsPermission()) {
            return PhoneActionOutcome.NeedsContactsPermission(
                spokenMessage = "I need Contacts permission to look up $cleanRecipient. Please tap Allow.",
                pendingAction = PendingPhoneAction("send_whatsapp_message", cleanRecipient, cleanMsg)
            )
        }
        val matches = findContactsByName(cleanRecipient)
        return when {
            matches.isEmpty() ->
                PhoneActionOutcome.Failed("I couldn't find $cleanRecipient in your contacts.")
            matches.size == 1 ->
                launchWhatsAppDirect(matches[0].displayName, matches[0].phoneNumber, cleanMsg, isAppInForeground)
            else -> {
                val names = matches.take(5).joinToString(", ") { "${it.displayName} (${it.phoneNumber})" }
                PhoneActionOutcome.NeedsContactChoice(
                    spokenMessage = "I found multiple contacts matching $cleanRecipient: $names. Which one should I message?",
                    matches = matches.take(5),
                    pendingAction = PendingPhoneAction("send_whatsapp_message", cleanRecipient, cleanMsg)
                )
            }
        }
    }

    private fun launchWhatsAppDirect(
        displayName: String,
        phoneNumber: String,
        message: String,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        val digits = LocalPhoneCommandParser.normalizeWhatsAppDigits(phoneNumber)
        if (digits.isEmpty()) {
            return PhoneActionOutcome.Failed("I couldn't find a valid phone number for $displayName.")
        }
        val uri = Uri.parse("https://api.whatsapp.com/send?phone=$digits&text=${Uri.encode(message)}")
        val pm = context.packageManager
        val waPkg = when {
            isPackageInstalled(pm, "com.whatsapp") -> "com.whatsapp"
            isPackageInstalled(pm, "com.whatsapp.w4b") -> "com.whatsapp.w4b"
            else -> null
        }
        val intent = Intent(Intent.ACTION_VIEW, uri).apply {
            if (waPkg != null) setPackage(waPkg)
        }
        val posted = launchActivitySafely(
            intent,
            "Tap to open WhatsApp chat with $displayName",
            "Message is ready to send",
            isAppInForeground
        )
        val spoken = if (posted) {
            "Tap the notification to open WhatsApp chat with $displayName."
        } else {
            "Opening WhatsApp chat with $displayName. Message is ready to send."
        }
        return PhoneActionOutcome.Executed(
            spokenMessage = spoken,
            detail = JSONObject()
                .put("whatsapp_chat_opened", digits)
                .put("recipient", displayName)
                .put("package", waPkg ?: "browser"),
            postedTapNotification = posted
        )
    }

    private fun sendSmsAction(
        recipient: String,
        message: String,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        val cleanRecipient = recipient.trim()
        val cleanMsg = message.trim()
        if (cleanRecipient.isEmpty() || cleanMsg.isEmpty()) {
            return PhoneActionOutcome.Failed("I need both a recipient and a message for SMS.")
        }
        if (LocalPhoneCommandParser.looksLikePhoneNumber(cleanRecipient)) {
            return launchSmsDirect(cleanRecipient, cleanRecipient, cleanMsg, isAppInForeground)
        }
        if (!hasContactsPermission()) {
            return PhoneActionOutcome.NeedsContactsPermission(
                spokenMessage = "I need Contacts permission to look up $cleanRecipient. Please tap Allow.",
                pendingAction = PendingPhoneAction("send_sms_message", cleanRecipient, cleanMsg)
            )
        }
        val matches = findContactsByName(cleanRecipient)
        return when {
            matches.isEmpty() ->
                PhoneActionOutcome.Failed("I couldn't find $cleanRecipient in your contacts.")
            matches.size == 1 ->
                launchSmsDirect(matches[0].displayName, matches[0].phoneNumber, cleanMsg, isAppInForeground)
            else -> {
                val names = matches.take(5).joinToString(", ") { "${it.displayName} (${it.phoneNumber})" }
                PhoneActionOutcome.NeedsContactChoice(
                    spokenMessage = "I found multiple contacts matching $cleanRecipient: $names. Which one should I text?",
                    matches = matches.take(5),
                    pendingAction = PendingPhoneAction("send_sms_message", cleanRecipient, cleanMsg)
                )
            }
        }
    }

    private fun launchSmsDirect(
        displayName: String,
        phoneNumber: String,
        message: String,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        val uri = Uri.parse("smsto:${Uri.encode(phoneNumber.trim())}")
        val intent = Intent(Intent.ACTION_SENDTO, uri).apply {
            putExtra("sms_body", message)
        }
        val posted = launchActivitySafely(
            intent,
            "Tap to open Messages for $displayName",
            "Your SMS is ready to send",
            isAppInForeground
        )
        val spoken = if (posted) {
            "Tap the notification to open Messages for $displayName."
        } else {
            "Opening Messages for $displayName. Your SMS is ready to send."
        }
        return PhoneActionOutcome.Executed(
            spokenMessage = spoken,
            detail = JSONObject().put("sms_drafted_to", phoneNumber.trim()).put("recipient", displayName),
            postedTapNotification = posted
        )
    }

    private fun callContactAction(
        recipient: String,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        val cleanRecipient = recipient.trim()
        if (cleanRecipient.isEmpty()) {
            return PhoneActionOutcome.Failed("Who would you like me to call?")
        }
        if (LocalPhoneCommandParser.looksLikePhoneNumber(cleanRecipient)) {
            return launchDialerDirect(cleanRecipient, cleanRecipient, isAppInForeground)
        }
        if (!hasContactsPermission()) {
            return PhoneActionOutcome.NeedsContactsPermission(
                spokenMessage = "I need Contacts permission to look up $cleanRecipient. Please tap Allow.",
                pendingAction = PendingPhoneAction("call_contact", cleanRecipient)
            )
        }
        val matches = findContactsByName(cleanRecipient)
        return when {
            matches.isEmpty() ->
                PhoneActionOutcome.Failed("I couldn't find $cleanRecipient in your contacts.")
            matches.size == 1 ->
                launchDialerDirect(matches[0].displayName, matches[0].phoneNumber, isAppInForeground)
            else -> {
                val names = matches.take(5).joinToString(", ") { "${it.displayName} (${it.phoneNumber})" }
                PhoneActionOutcome.NeedsContactChoice(
                    spokenMessage = "I found multiple contacts matching $cleanRecipient: $names. Which one should I call?",
                    matches = matches.take(5),
                    pendingAction = PendingPhoneAction("call_contact", cleanRecipient)
                )
            }
        }
    }

    private fun launchDialerDirect(
        displayName: String,
        phoneNumber: String,
        isAppInForeground: Boolean = true
    ): PhoneActionOutcome {
        val intent = Intent(Intent.ACTION_DIAL, Uri.parse("tel:${Uri.encode(phoneNumber.trim())}"))
        val posted = launchActivitySafely(
            intent,
            "Tap to call $displayName",
            "Opening dialer with $phoneNumber",
            isAppInForeground
        )
        val spoken = if (posted) {
            "Tap the notification to open the dialer for $displayName."
        } else {
            "Opening the dialer for $displayName."
        }
        return PhoneActionOutcome.Executed(
            spokenMessage = spoken,
            detail = JSONObject().put("dialer_opened_for", phoneNumber.trim()).put("recipient", displayName),
            postedTapNotification = posted
        )
    }

    private fun hasContactsPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CONTACTS) ==
            PackageManager.PERMISSION_GRANTED

    private fun findContactsByName(queryName: String): List<ContactMatch> {
        val results = mutableListOf<ContactMatch>()
        val seen = mutableSetOf<String>()
        val projection = arrayOf(
            ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
            ContactsContract.CommonDataKinds.Phone.NUMBER
        )
        val selection = "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} LIKE ?"
        val selectionArgs = arrayOf("%${queryName.trim()}%")
        try {
            context.contentResolver.query(
                ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                projection,
                selection,
                selectionArgs,
                "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} ASC"
            )?.use { cursor ->
                val nameIdx = cursor.getColumnIndex(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME)
                val numIdx = cursor.getColumnIndex(ContactsContract.CommonDataKinds.Phone.NUMBER)
                while (cursor.moveToNext()) {
                    val name = if (nameIdx >= 0) cursor.getString(nameIdx).orEmpty().trim() else ""
                    val rawNum = if (numIdx >= 0) cursor.getString(numIdx).orEmpty().trim() else ""
                    val normalizedKey = "${name.lowercase()}|${rawNum.replace(Regex("[^0-9+]"), "")}"
                    if (name.isNotEmpty() && rawNum.isNotEmpty() && seen.add(normalizedKey)) {
                        results.add(ContactMatch(displayName = name, phoneNumber = rawNum))
                    }
                }
            }
        } catch (_: Exception) {
            return emptyList()
        }
        // Prefer exact match if one exists among partial matches.
        val exact = results.filter { it.displayName.equals(queryName.trim(), ignoreCase = true) }
        return if (exact.isNotEmpty()) exact else results
    }

    /**
     * Starts an activity intent safely. On Android 10+, background launches are blocked unless
     * the app holds SYSTEM_ALERT_WINDOW ("Display over other apps"); in that case, posts a quick
     * tappable notification and returns `true`.
     */
    private fun launchActivitySafely(
        intent: Intent,
        notifTitle: String,
        notifText: String,
        isAppInForeground: Boolean
    ): Boolean {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val canDrawOverlays = Settings.canDrawOverlays(context)
        if (!isAppInForeground && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && !canDrawOverlays) {
            postTapNotification(intent, notifTitle, notifText)
            return true
        }
        return try {
            context.startActivity(intent)
            false
        } catch (_: SecurityException) {
            postTapNotification(intent, notifTitle, notifText)
            true
        } catch (_: Exception) {
            postTapNotification(intent, notifTitle, notifText)
            true
        }
    }

    private fun postTapNotification(intent: Intent, title: String, text: String) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                ACTION_CHANNEL_ID,
                "Jarvis Quick Actions",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Tap to open apps or chats launched by Jarvis from the background."
            }
            nm.createNotificationChannel(ch)
        }
        val reqCode = (System.currentTimeMillis() and 0xFFFF).toInt()
        val pi = PendingIntent.getActivity(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notif = NotificationCompat.Builder(context, ACTION_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_jarvis)
            .setContentTitle(title)
            .setContentText(text)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        nm.notify(ACTION_NOTIFICATION_BASE_ID + (reqCode % 100), notif)
    }

    private fun isPackageInstalled(pm: PackageManager, packageName: String): Boolean {
        return try {
            pm.getPackageInfo(packageName, 0)
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun getAppLabel(packageName: String): String? {
        return try {
            val appInfo = context.packageManager.getApplicationInfo(packageName, 0)
            context.packageManager.getApplicationLabel(appInfo)?.toString()
        } catch (_: Exception) {
            null
        }
    }

    private fun elapsedMs(startedNano: Long): Double =
        (System.nanoTime() - startedNano) / 1_000_000.0

    private fun getDeviceStatus(): JSONObject {
        val batteryIntent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = batteryIntent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = batteryIntent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val status = batteryIntent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val pct = if (level >= 0 && scale > 0) (level * 100) / scale else -1
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL
        val service = JarvisAccessibilityService.instance
        return JSONObject().apply {
            put("battery_percent", pct)
            put("charging", charging)
            put("accessibility_connected", service != null)
            put("foreground_package", service?.currentPackageName() ?: "")
        }
    }

    private fun openUrl(rawUrl: String): JSONObject {
        val url = rawUrl.trim()
        require(url.startsWith("http://") || url.startsWith("https://")) {
            "URL must start with http:// or https://."
        }
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return JSONObject().put("opened_url", url)
    }

    private fun setAlarm(hour: Int, minute: Int, label: String): JSONObject {
        require(hour in 0..23 && minute in 0..59) { "Invalid alarm time: $hour:$minute" }
        val intent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
            putExtra(AlarmClock.EXTRA_HOUR, hour)
            putExtra(AlarmClock.EXTRA_MINUTES, minute)
            putExtra(AlarmClock.EXTRA_MESSAGE, label)
            putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return JSONObject().apply {
            put("hour", hour)
            put("minute", minute)
            put("label", label)
        }
    }

    private fun globalAction(action: String): JSONObject {
        val service = JarvisAccessibilityService.instance
            ?: throw IllegalStateException("AccessibilityService is not enabled. Enable JARVIS Agent in Android Settings.")
        val ok = service.performNamedGlobalAction(action)
        if (!ok) {
            throw IllegalStateException("Accessibility global action failed or unsupported: $action")
        }
        return JSONObject().put("action", action)
    }

    private fun readScreenText(): JSONObject {
        val service = JarvisAccessibilityService.instance
            ?: throw IllegalStateException("AccessibilityService is not enabled. Enable JARVIS Agent in Android Settings.")
        val lines = service.readScreenText()
        return JSONObject().put("lines", JSONArray(lines))
    }

    private fun tapText(text: String): JSONObject {
        require(text.isNotBlank()) { "Missing required 'text' argument." }
        val service = JarvisAccessibilityService.instance
            ?: throw IllegalStateException("AccessibilityService is not enabled. Enable JARVIS Agent in Android Settings.")
        val ok = service.tapNodeByText(text)
        if (!ok) {
            throw IllegalStateException("No clickable node matching '$text' was found on screen.")
        }
        return JSONObject().put("tapped", text)
    }

    private fun launchUpiPayment(upiId: String, amount: Double, note: String): JSONObject {
        require(upiId.contains("@") && amount > 0.0) {
            "Valid UPI ID and positive amount are required."
        }
        val uri = Uri.Builder()
            .scheme("upi")
            .authority("pay")
            .appendQueryParameter("pa", upiId.trim())
            .appendQueryParameter("am", String.format("%.2f", amount))
            .appendQueryParameter("cu", "INR")
            .appendQueryParameter("tn", note)
            .build()
        val intent = Intent(Intent.ACTION_VIEW, uri).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return JSONObject().apply {
            put("upi_intent_launched", true)
            put("upi_id", upiId.trim())
            put("amount", amount)
        }
    }
}
