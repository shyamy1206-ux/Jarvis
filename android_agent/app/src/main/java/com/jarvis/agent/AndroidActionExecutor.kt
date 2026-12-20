package com.jarvis.agent

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.BatteryManager
import android.provider.AlarmClock
import android.telephony.SmsManager
import org.json.JSONArray
import org.json.JSONObject

/**
 * Executes real Android Intents and AccessibilityService commands.
 * Never fabricates success: returns explicit error messages on failure or missing permissions.
 */
class AndroidActionExecutor(
    private val context: Context,
    private val deviceId: String
) {
    private val appAliases = mapOf(
        "youtube" to "com.google.android.youtube",
        "whatsapp" to "com.whatsapp",
        "maps" to "com.google.android.apps.maps",
        "chrome" to "com.android.chrome",
        "gmail" to "com.google.android.gm",
        "settings" to "com.android.settings",
        "camera" to "com.android.camera2"
    )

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
                "android_open_app" -> openApp(request.arguments.optString("app"))
                "android_open_url" -> openUrl(request.arguments.optString("url"))
                "android_set_alarm" -> setAlarm(
                    request.arguments.getInt("hour"),
                    request.arguments.getInt("minute"),
                    request.arguments.optString("label", "JARVIS Alarm")
                )
                "android_global_action" -> globalAction(request.arguments.optString("action"))
                "android_read_screen_text" -> readScreenText()
                "android_tap_text" -> tapText(request.arguments.optString("text"))
                "android_send_sms" -> sendSms(
                    request.arguments.optString("phone_number"),
                    request.arguments.optString("message")
                )
                "android_send_whatsapp" -> sendWhatsApp(
                    request.arguments.optString("phone_number"),
                    request.arguments.optString("message")
                )
                "android_place_call" -> placeCall(request.arguments.optString("phone_number"))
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

    private fun openApp(rawApp: String): JSONObject {
        val key = rawApp.trim()
        require(key.isNotEmpty()) { "Missing required 'app' argument." }
        val pkg = appAliases[key.lowercase()] ?: key
        val launchIntent = context.packageManager.getLaunchIntentForPackage(pkg)
            ?: throw IllegalStateException("App not found or cannot be launched: $pkg")
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(launchIntent)
        return JSONObject().put("launched_package", pkg)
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

    private fun sendSms(phoneNumber: String, message: String): JSONObject {
        require(phoneNumber.isNotBlank() && message.isNotBlank()) {
            "Both phone_number and message are required."
        }
        val smsManager = context.getSystemService(SmsManager::class.java)
            ?: throw IllegalStateException("SmsManager unavailable on this device.")
        smsManager.sendTextMessage(phoneNumber.trim(), null, message, null, null)
        return JSONObject().put("sent_to", phoneNumber.trim())
    }

    private fun sendWhatsApp(phoneNumber: String, message: String): JSONObject {
        val cleanPhone = phoneNumber.replace(Regex("[^0-9]"), "")
        require(cleanPhone.isNotEmpty() && message.isNotBlank()) {
            "Valid phone_number and message are required."
        }
        val encoded = Uri.encode(message)
        val uri = Uri.parse("https://api.whatsapp.com/send?phone=$cleanPhone&text=$encoded")
        val intent = Intent(Intent.ACTION_VIEW, uri).apply {
            setPackage("com.whatsapp")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return JSONObject().put("whatsapp_chat_opened", cleanPhone)
    }

    private fun placeCall(phoneNumber: String): JSONObject {
        val num = phoneNumber.trim()
        require(num.isNotEmpty()) { "phone_number is required." }
        val intent = Intent(Intent.ACTION_CALL, Uri.parse("tel:$num")).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return JSONObject().put("calling", num)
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
