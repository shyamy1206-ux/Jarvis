package com.jarvis.agent.hud

/**
 * Pluggable wearable display contract for Milestone 40.
 *
 * The JARVIS Brain pushes identical 3-line [HudCard] frames over /ws/hud regardless
 * of whether the user is viewing them on [PhoneHudSimulator] or real Bluetooth LE
 * micro-OLED smart glasses via [BleGlassesStub].
 */
interface HudDisplayAdapter {
    /** Human-readable adapter identifier (e.g., "phone_hud_simulator", "ble_glasses_stub"). */
    val adapterName: String

    /** Whether the underlying display sink is currently ready to accept frames. */
    val isConnected: Boolean

    /** Open or attach the display sink. Returns true when ready. */
    fun connect(): Boolean

    /** Release display resources cleanly without shutting down the Brain. */
    fun disconnect()

    /** Render a 3-line [HudCard] (or blank the screen when [HudCard.isBlank] is true). */
    fun render(card: HudCard)

    /** Immediately clear the display surface to pure black. */
    fun clear()

    /**
     * Optional horizontal flip for pepper's-ghost / windshield beam-splitter reflection.
     * Non-reflective displays may safely ignore this.
     */
    fun setMirrored(mirrored: Boolean) {}
}
