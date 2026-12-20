package com.jarvis.agent.hud

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import com.jarvis.agent.BuildConfig

/**
 * High-contrast black-background, crisp blue-and-white phone simulator implementing
 * [HudDisplayAdapter], with an optional mirrored "pepper's ghost / windshield reflection" toggle.
 */
class PhoneHudSimulator(
    private val onRenderFrame: ((card: HudCard, mirrored: Boolean) -> Unit)? = null
) : HudDisplayAdapter {

    override val adapterName: String = "phone_hud_simulator"

    @Volatile
    private var connected: Boolean = false

    @Volatile
    var isMirrored: Boolean = false
        private set

    @Volatile
    var currentCard: HudCard = HudCard.blank(HudMode.LIVE_SUBTITLES)
        private set

    override val isConnected: Boolean
        get() = connected

    override fun connect(): Boolean {
        connected = true
        return true
    }

    override fun disconnect() {
        connected = false
    }

    override fun render(card: HudCard) {
        currentCard = card
        onRenderFrame?.invoke(card, isMirrored)
    }

    override fun clear() {
        currentCard = HudCard.blank(currentCard.mode)
        onRenderFrame?.invoke(currentCard, isMirrored)
    }

    override fun setMirrored(mirrored: Boolean) {
        isMirrored = mirrored
        onRenderFrame?.invoke(currentCard, isMirrored)
    }

    companion object {
        const val COLOR_BG_BLACK = 0xFF000000.toInt()
        const val COLOR_HUD_BLUE = 0xFF38BDF8.toInt()
        const val COLOR_HUD_WHITE = 0xFFFFFFFF.toInt()
        const val COLOR_HUD_ALERT = 0xFFF87171.toInt()
        const val COLOR_HUD_DIM = 0xFF0F172A.toInt()
    }
}

/**
 * Full-screen Android Activity rendering [PhoneHudSimulator] on pure OLED black
 * with crisp blue-and-white 3-line HUD captions and pepper's-ghost mirror toggle.
 */
class PhoneHudSimulatorActivity : AppCompatActivity() {

    private lateinit var mirrorContainer: LinearLayout
    private lateinit var modeBadgeView: TextView
    private lateinit var lineViews: List<TextView>
    private lateinit var statusLineView: TextView
    private lateinit var mirrorToggleBtn: Button
    private lateinit var nextStepBtn: Button

    private lateinit var simulator: PhoneHudSimulator
    private var hudClient: HudWebSocketClient? = null
    private var mirrored: Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val root = FrameLayout(this).apply {
            setBackgroundColor(PhoneHudSimulator.COLOR_BG_BLACK)
        }

        mirrorContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(48, 48, 48, 48)
        }

        modeBadgeView = TextView(this).apply {
            setTextColor(PhoneHudSimulator.COLOR_HUD_BLUE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            typeface = Typeface.MONOSPACE
            letterSpacing = 0.14f
            gravity = Gravity.CENTER
            setPadding(0, 0, 0, 24)
            text = "LIVE SUBTITLES"
        }
        mirrorContainer.addView(modeBadgeView)

        lineViews = (0 until HudCard.MAX_LINES).map { idx ->
            TextView(this).apply {
                setTextColor(if (idx == 0) PhoneHudSimulator.COLOR_HUD_BLUE else PhoneHudSimulator.COLOR_HUD_WHITE)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, if (idx == 0) 24f else 22f)
                typeface = if (idx == 0) {
                    Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
                } else {
                    Typeface.MONOSPACE
                }
                gravity = Gravity.CENTER
                maxLines = 1
                setPadding(0, 8, 0, 8)
                text = ""
            }.also { mirrorContainer.addView(it) }
        }

        root.addView(
            mirrorContainer,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT,
                Gravity.CENTER
            )
        )

        val controlsBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(24, 16, 24, 24)
        }

        statusLineView = TextView(this).apply {
            setTextColor(Color.parseColor("#64748B"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            typeface = Typeface.MONOSPACE
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            text = "HUD: Connecting..."
        }
        controlsBar.addView(statusLineView)

        nextStepBtn = Button(this).apply {
            text = "Next Step"
            setTextColor(PhoneHudSimulator.COLOR_HUD_WHITE)
            setBackgroundColor(PhoneHudSimulator.COLOR_HUD_DIM)
            setOnClickListener { hudClient?.sendNextStep() }
        }
        controlsBar.addView(nextStepBtn)

        mirrorToggleBtn = Button(this).apply {
            text = "Mirror: OFF"
            setTextColor(PhoneHudSimulator.COLOR_HUD_BLUE)
            setBackgroundColor(PhoneHudSimulator.COLOR_HUD_DIM)
            setOnClickListener {
                mirrored = !mirrored
                simulator.setMirrored(mirrored)
                text = if (mirrored) "Mirror: ON" else "Mirror: OFF"
            }
        }
        controlsBar.addView(mirrorToggleBtn)

        root.addView(
            controlsBar,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM
            )
        )

        setContentView(root)
        enterImmersiveMode()

        simulator = PhoneHudSimulator { card, isMirrored ->
            runOnUiThread { applyCard(card, isMirrored) }
        }
        simulator.connect()

        val prefs = encryptedPrefs()
        val baseWsUrl = intent.getStringExtra(EXTRA_WS_URL)
            ?: prefs.getString("ws_url", BuildConfig.DEFAULT_WS_URL)
            ?: ""
        val token = intent.getStringExtra(EXTRA_AUTH_TOKEN)
            ?: prefs.getString("auth_token", "")
            ?: ""

        if (baseWsUrl.isNotBlank() && token.isNotBlank()) {
            val hudWsUrl = buildHudWsUrl(baseWsUrl)
            hudClient = HudWebSocketClient(
                hudWsUrl = hudWsUrl,
                authToken = token,
                adapter = simulator,
                onStatusChange = { status -> runOnUiThread { statusLineView.text = "HUD: $status" } }
            ).also { it.connect() }
        } else {
            statusLineView.text = "HUD: Simulator preview (configure Brain URL & token)"
            simulator.render(
                HudCard(
                    cardId = "preview",
                    mode = HudMode.LIVE_SUBTITLES,
                    kind = HudCardKind.STATUS,
                    lines = listOf("JARVIS HUD READY", "Pair Brain URL & token", "Toggle Mirror for reflection")
                )
            )
        }
    }

    private fun applyCard(card: HudCard, isMirrored: Boolean) {
        // Horizontal flip for pepper's-ghost / windshield reflection optics
        mirrorContainer.scaleX = if (isMirrored) -1f else 1f

        if (card.isBlank) {
            modeBadgeView.visibility = View.INVISIBLE
            lineViews.forEach { it.text = "" }
            return
        }

        modeBadgeView.visibility = View.VISIBLE
        modeBadgeView.text = card.mode.label
        val accentColor = if (card.isUrgent || card.kind == HudCardKind.ALERT) {
            PhoneHudSimulator.COLOR_HUD_ALERT
        } else {
            PhoneHudSimulator.COLOR_HUD_BLUE
        }
        modeBadgeView.setTextColor(accentColor)

        val clamped = card.clampedLines()
        lineViews.forEachIndexed { idx, tv ->
            tv.text = clamped.getOrElse(idx) { "" }
            tv.setTextColor(if (idx == 0) accentColor else PhoneHudSimulator.COLOR_HUD_WHITE)
        }
    }

    private fun enterImmersiveMode() {
        window.insetsController?.let { controller ->
            controller.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
            controller.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
    }

    private fun buildHudWsUrl(rawUrl: String): String {
        val base = rawUrl.trim().substringBefore("/ws/").trimEnd('/')
        return "$base/ws/hud"
    }

    private fun encryptedPrefs() = EncryptedSharedPreferences.create(
        this,
        "jarvis_secure_prefs",
        MasterKey.Builder(this).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    override fun onDestroy() {
        hudClient?.disconnect()
        simulator.disconnect()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_WS_URL = "extra_ws_url"
        const val EXTRA_AUTH_TOKEN = "extra_auth_token"
    }
}
