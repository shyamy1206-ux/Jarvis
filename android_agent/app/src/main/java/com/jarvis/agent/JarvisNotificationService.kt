package com.jarvis.agent

import android.app.Notification
import android.app.NotificationManager
import android.os.Build
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONObject

/**
 * Plain-text-only notification payload forwarded to JARVIS Brain.
 *
 * Security invariant: strictly contains plain text fields (app_name, title,
 * short_snippet, timestamp). Never holds PendingIntent objects, remote views,
 * extras Bundles, or raw action tokens.
 */
data class PlainNotificationPayload(
    val appName: String,
    val title: String,
    val shortSnippet: String,
    val timestamp: Long
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("app_name", appName)
        put("title", title)
        put("short_snippet", shortSnippet)
        put("timestamp", timestamp)
    }
}

/**
 * Privacy-first local notification filter running on Android.
 *
 * - Manifest configures [NotificationListenerService.META_DATA_DEFAULT_FILTER_TYPES]
 *   to `conversations|alerting` so silent and ongoing system noise is ignored by the OS.
 * - Runtime guard also drops ongoing, non-clearable, group-summary, and low-priority alerts.
 * - Hard-ignores banking apps, UPI/payment apps, password managers, authenticators,
 *   and any message containing OTP/PIN/CVV/2FA keywords locally before leaving the phone.
 * - Extracts ONLY plain text (`app_name`, `title`, `short_snippet`, `timestamp`).
 */
class JarvisNotificationService : NotificationListenerService() {

    companion object {
        /** Reference constant matching AndroidManifest `<meta-data>` default filter types. */
        const val FILTER_TYPES_META_DATA = META_DATA_DEFAULT_FILTER_TYPES
        const val FILTER_TYPES_VALUE = "conversations|alerting"
        const val MAX_SNIPPET_LENGTH = 160

        /** Optional bridge wired by [JarvisForegroundService] to emit sanitized JSON frames. */
        @Volatile
        var notificationForwarder: ((JSONObject) -> Unit)? = null

        private val SENSITIVE_PACKAGES: Set<String> = setOf(
            // UPI & Payment apps
            "com.google.android.apps.nbu.paisa.user", // Google Pay
            "com.phonepe.app",
            "net.one97.paytm",
            "in.org.npci.upiapp", // BHIM
            "com.dreamplug.androidapp", // CRED
            "in.amazon.mShop.android.shopping",
            "com.mobikwik_new",
            "com.freecharge.android",
            "com.whatsapp.w4b.payments",
            // Banking apps (India & global common)
            "com.sbi.lotusintouch",
            "com.sbi.SBIFreedomPlus",
            "com.snapwork.hdfc",
            "com.csam.icici.bank.imobile",
            "com.axis.mobile",
            "com.msf.kbank.mobile", // Kotak
            "com.boi.ua.android",
            "com.pnb.mBanking",
            "com.canarabank.mobility",
            "com.unionbank.ecommerce.mobile.android",
            "com.indusind.mobile",
            "com.yesbank",
            "com.idfcfirstbank.optimus",
            "com.rblbank.mobank",
            "com.federalbank.fedmobile",
            "com.chase.sig.android",
            "com.wf.wellsfargomobile",
            "com.infonow.bofa",
            "com.citi.citimobile",
            // Password managers & authenticators
            "com.x8bit.bitwarden",
            "com.bitwarden.mobile",
            "com.agilebits.onepassword",
            "com.onepassword.android",
            "com.lastpass.lpandroid",
            "com.dashlane",
            "keepass2android.keepass2android",
            "com.kunzisoft.keepass.free",
            "com.google.android.apps.authenticator2",
            "com.authy.authy",
            "com.azure.authenticator",
            "com.duosecurity.duomobile",
            "com.nordpass.android.app.password.manager",
            "proton.android.pass",
            "me.proton.android.authenticator"
        )

        private val SENSITIVE_APP_REGEX = Regex(
            pattern = """\b(bank|banking|upi|gpay|google\s*pay|phonepe|paytm|bhim|cred|yono|hdfc|icici|sbi|axis|kotak|netbanking|imobile|password|bitwarden|1password|onepassword|lastpass|keepass|dashlane|nordpass|proton\s*pass|authenticator|authy|keychain|vault|wallet)\b""",
            option = RegexOption.IGNORE_CASE
        )

        private val SENSITIVE_CONTENT_REGEX = Regex(
            pattern = """(\botp\b|\bo\.t\.p\.\b|\bone[- ]time[- ]password\b|\bverification\s*code\b|\bsecurity\s*code\b|\bsecret\s*code\b|\bauth(?:entication)?\s*code\b|\bmpin\b|\bupi\s*pin\b|\batm\s*pin\b|\bpin\b|\bpasscode\b|\bcvv\b|\b2fa\b|\bdo\s+not\s+share\b|ओटीपी|पिन)""",
            option = RegexOption.IGNORE_CASE
        )

        /**
         * Returns true if the package name or app display label belongs to a
         * banking, UPI, payment, password manager, or authenticator app.
         */
        fun isSensitiveApp(packageName: String, appName: String): Boolean {
            val pkgLower = packageName.trim().lowercase()
            if (pkgLower in SENSITIVE_PACKAGES) return true
            if (pkgLower.contains(".bank") || pkgLower.contains("bank.") ||
                pkgLower.contains("upi") || pkgLower.contains("authenticator") ||
                pkgLower.contains("bitwarden") || pkgLower.contains("onepassword") ||
                pkgLower.contains("keepass") || pkgLower.contains("lastpass") ||
                pkgLower.contains("password")
            ) {
                return true
            }
            return SENSITIVE_APP_REGEX.containsMatchIn(appName)
        }

        /**
         * Returns true if title or body contains OTP, PIN, CVV, 2FA, or secret-code keywords.
         */
        fun containsSensitiveKeyword(title: String, snippet: String): Boolean {
            val combined = "$title $snippet"
            return SENSITIVE_CONTENT_REGEX.containsMatchIn(combined)
        }

        /**
         * Clean and bound plain text so only a concise snippet leaves the device.
         */
        fun sanitizeText(raw: CharSequence?, maxLength: Int = MAX_SNIPPET_LENGTH): String {
            if (raw.isNullOrBlank()) return ""
            val cleaned = raw.toString()
                .replace(Regex("[\\u0000-\\u001F\\u007F]+"), " ")
                .replace(Regex("\\s+"), " ")
                .trim()
            return if (cleaned.length <= maxLength) cleaned else cleaned.take(maxLength).trimEnd()
        }

        /**
         * Pure filter helper returning a [PlainNotificationPayload] ONLY when safe to forward,
         * or null when dropped locally for privacy or noise reasons.
         */
        fun buildSafePayload(
            packageName: String,
            appName: String,
            rawTitle: CharSequence?,
            rawText: CharSequence?,
            timestamp: Long
        ): PlainNotificationPayload? {
            val cleanApp = sanitizeText(appName, maxLength = 80).ifBlank { return null }
            val cleanTitle = sanitizeText(rawTitle, maxLength = 100)
            val cleanSnippet = sanitizeText(rawText, maxLength = MAX_SNIPPET_LENGTH)

            if (cleanTitle.isBlank() && cleanSnippet.isBlank()) return null
            if (isSensitiveApp(packageName, cleanApp)) return null
            if (containsSensitiveKeyword(cleanTitle, cleanSnippet)) return null

            return PlainNotificationPayload(
                appName = cleanApp,
                title = cleanTitle,
                shortSnippet = cleanSnippet,
                timestamp = timestamp
            )
        }
    }

    override fun onListenerConnected() {
        super.onListenerConnected()
        // Defense-in-depth on API 31+: ensure only conversations & alerting pass through.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            migrateNotificationFilter(
                FLAG_FILTER_TYPE_CONVERSATIONS or FLAG_FILTER_TYPE_ALERTING,
                emptyList()
            )
        }
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null) return
        val pkg = sbn.packageName.orEmpty()
        // Ignore our own foreground/status notifications and empty packages.
        if (pkg.isBlank() || pkg == packageName) return

        val notification = sbn.notification ?: return
        if (!isAlertingOrConversation(sbn, notification)) return

        val appName = resolveAppName(pkg)
        val extras = notification.extras ?: return
        val rawTitle = extras.getCharSequence(Notification.EXTRA_TITLE)
            ?: extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)
        val rawText = extras.getCharSequence(Notification.EXTRA_TEXT)
            ?: extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
            ?: extras.getCharSequence(Notification.EXTRA_SUB_TEXT)

        val payload = buildSafePayload(
            packageName = pkg,
            appName = appName,
            rawTitle = rawTitle,
            rawText = rawText,
            timestamp = sbn.postTime
        ) ?: return

        // Forward strictly plain-text JSON (no PendingIntent, no actions, no extras).
        notificationForwarder?.invoke(payload.toJson())
    }

    private fun isAlertingOrConversation(
        sbn: StatusBarNotification,
        notification: Notification
    ): Boolean {
        if (sbn.isOngoing || !sbn.isClearable) return false
        if ((notification.flags and Notification.FLAG_GROUP_SUMMARY) != 0) return false
        if ((notification.flags and Notification.FLAG_ONGOING_EVENT) != 0) return false
        if ((notification.flags and Notification.FLAG_FOREGROUND_SERVICE) != 0) return false

        // Ignore silent/background system categories.
        val category = notification.category
        if (category == Notification.CATEGORY_SERVICE ||
            category == Notification.CATEGORY_PROGRESS ||
            category == Notification.CATEGORY_SYSTEM ||
            category == Notification.CATEGORY_STATUS ||
            category == Notification.CATEGORY_TRANSPORT
        ) {
            return false
        }

        // Check channel importance (API 26+) or legacy priority.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ranking = Ranking()
            if (currentRanking.getRanking(sbn.key, ranking)) {
                if (ranking.importance <= NotificationManager.IMPORTANCE_LOW) {
                    return false
                }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && ranking.isConversation) {
                    return true
                }
            }
        } else if (notification.priority < Notification.PRIORITY_DEFAULT) {
            return false
        }

        return true
    }

    private fun resolveAppName(pkg: String): String = try {
        val pm = packageManager
        val info = pm.getApplicationInfo(pkg, 0)
        pm.getApplicationLabel(info).toString()
    } catch (_: Exception) {
        pkg.substringAfterLast('.').replaceFirstChar { it.uppercaseChar() }
    }
}
