package com.jarvis.agent

/**
 * On-device defense-in-depth safety guardrails for the universal cross-app screen agent.
 * Never relies solely on the LLM: enforced directly inside Kotlin before reading,
 * screenshotting, or tapping any screen.
 */
object ScreenAgentSafety {

    private val BLOCKED_PACKAGE_SUBSTRINGS = listOf(
        // UPI & payment apps
        "com.google.android.apps.nbu.paisa", // Google Pay
        "com.phonepe.app",
        "net.one97.paytm",
        "in.org.npci.upiapp", // BHIM
        "com.mobikwik_new",
        "com.freecharge.android",
        "com.dreamplug.androidapp", // CRED
        "club.cred",
        "com.paypal.android.p2pmobile",
        "com.razorpay",
        "com.bharatpe",
        "com.slice",
        "com.naviapp",
        "com.jupiter.money",
        "com.fi.money",
        "money.fi",
        // Banking apps
        "com.sbi.",
        "sbi.lotusintouch", // YONO SBI
        "com.snapwork.hdfc",
        "com.hdfcbank.",
        "com.csam.icici.bank",
        "com.icicibank.",
        "com.axis.mobile",
        "com.msf.kbank.mobile", // Kotak
        "com.bankofbaroda",
        "com.pnb.",
        "com.canara.",
        "com.unionbank.",
        "com.indusind.",
        "com.yesbank.",
        "com.federalbank",
        "com.idfcfirstbank",
        "com.bandhanbank",
        "com.rblbank",
        "com.standardchartered",
        "com.citibank",
        "com.hsbc.",
        // Password managers & authenticators
        "com.x8bit.bitwarden",
        "com.onepassword.android",
        "com.agilebits.onepassword",
        "com.lastpass.lpandroid",
        "com.dashlane",
        "keepass2android",
        "com.kunzisoft.keepass",
        "com.google.android.apps.authenticator2",
        "com.authy.authy",
        "com.duosecurity.duomobile",
        "com.azure.authenticator",
        "com.microsoft.authenticator",
        // Android permission, installer & credential screens
        "com.android.permissioncontroller",
        "com.google.android.permissioncontroller",
        "com.android.packageinstaller",
        "com.google.android.packageinstaller",
        "com.android.keychain",
        "com.android.credentialmanager",
        "com.android.gms.auth",
        "com.android.settings.password"
    )

    private val BLOCKED_OPEN_APP_TOKENS = listOf(
        "google pay", "gpay", "phonepe", "paytm", "bhim", "yono",
        "bitwarden", "1password", "lastpass", "dashlane", "authenticator",
        "netbanking", "hdfc bank", "icici bank", "sbi bank", "axis bank",
        "kotak bank", "cred"
    )

    private val SENSITIVE_SETTINGS_KEYWORDS = listOf(
        "password", "passwords", "passkey", "screen lock", "fingerprint",
        "face unlock", "biometric", "security & privacy", "device admin",
        "credential", "payment method", "upi pin", "enter pin", "enter mpin"
    )

    private val IRREVERSIBLE_REGEX = Regex(
        """\b(send|pay|pay now|transfer|delete|remove|post|publish|call|buy|buy now|order|place order|uninstall|submit|checkout|confirm payment|proceed to pay)\b""",
        RegexOption.IGNORE_CASE
    )

    private val MULTI_STEP_VERBS = Regex(
        """\b(open|kar|kadh|ghen|ghye|find|search|send|share|download|upload|reply|forward|extract|answer|solve|summarize|read|check|nikal|bhej|kholo|dhund|tayaar|milale)\b""",
        RegexOption.IGNORE_CASE
    )

    private val MULTI_STEP_CONNECTORS = Regex(
        """\b(and|then|ani|mag|tyat|tyanantar|tyachya|aur|phir|usme|after|into|from|kadun|madhun|madhe|varti|se|mein)\b""",
        RegexOption.IGNORE_CASE
    )

    /** Returns (isBlocked, reason). */
    fun checkPackageBlocked(packageName: String, screenTexts: List<String> = emptyList()): Pair<Boolean, String> {
        val pkg = packageName.trim().lowercase()
        if (pkg.isEmpty()) return false to ""

        for (prefix in BLOCKED_PACKAGE_SUBSTRINGS) {
            if (pkg.contains(prefix)) {
                return true to "Blocked sensitive app ($packageName) for UPI/banking/security safety."
            }
        }

        if (pkg == "com.android.settings" ||
            pkg == "com.samsung.android.settings" ||
            pkg == "com.miui.securitycenter"
        ) {
            val joined = screenTexts.joinToString(" ").lowercase()
            for (kw in SENSITIVE_SETTINGS_KEYWORDS) {
                if (joined.contains(kw)) {
                    return true to "Blocked sensitive Settings screen containing '$kw'."
                }
            }
        }

        return false to ""
    }

    /** Returns (isBlocked, reason) before launching an app requested by the planner. */
    fun checkOpenAppBlocked(target: String): Pair<Boolean, String> {
        val low = target.trim().lowercase()
        if (low.isEmpty()) return false to ""
        val (pkgBlocked, reason) = checkPackageBlocked(low)
        if (pkgBlocked) return true to reason
        for (token in BLOCKED_OPEN_APP_TOKENS) {
            if (low.contains(token)) {
                return true to "Refusing to open blocked payment or security app '$target'."
            }
        }
        return false to ""
    }

    /** Returns matched keyword if tapping this label requires explicit user Allow / Deny. */
    fun findIrreversibleKeyword(label: String): String? {
        val clean = label.trim()
        if (clean.isEmpty()) return null
        return IRREVERSIBLE_REGEX.find(clean)?.value
    }

    /**
     * Heuristic to distinguish long multi-step cross-app requests (English / Marathi / Hindi /
     * Minglish / Hinglish) from simple single-turn chat questions.
     */
    fun looksLikeMultiStepTask(prompt: String): Boolean {
        val clean = prompt.trim()
        if (clean.length < 24) return false
        val words = clean.split(Regex("\\s+")).size
        if (words < 5) return false
        val hasAppCue = Regex(
            """\b(whatsapp|gmail|mail|chrome|drive|notes|docs|gemini|youtube|instagram|pdf|group|inbox|browser|telegram|files|gallery|photos)\b""",
            RegexOption.IGNORE_CASE
        ).containsMatchIn(clean)
        val verbCount = MULTI_STEP_VERBS.findAll(clean).count()
        val hasConnector = MULTI_STEP_CONNECTORS.containsMatchIn(clean)
        return (hasAppCue && verbCount >= 1 && hasConnector) || (verbCount >= 2 && hasConnector)
    }
}
