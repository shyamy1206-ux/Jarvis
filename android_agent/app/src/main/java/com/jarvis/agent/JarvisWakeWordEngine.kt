package com.jarvis.agent

import java.util.Locale
import java.util.regex.Pattern

/**
 * Live hands-free wake-word state mirrored directly under the center holographic face.
 */
enum class JarvisWakeState(val statusLabel: String) {
    WAITING("LISTENING FOR \"JARVIS\""),
    LISTENING("LISTENING..."),
    THINKING("THINKING..."),
    SPEAKING("SPEAKING..."),
    PAUSED("MIC PAUSED")
}

sealed class WakeAction {
    data object Ignore : WakeAction()
    data object AwaitCommand : WakeAction()
    data class DispatchText(val command: String) : WakeAction()
}

/**
 * Pure-Kotlin whole-word matcher for the single word "Jarvis" (JVM unit-testable).
 *
 * Supports both speaking styles:
 * - Pause style:      "Jarvis"                  -> (true, "")
 * - One-breath style: "Jarvis, what time is it" -> (true, "what time is it")
 * - Unrelated speech: "open chrome"             -> (false, "")
 * - False substring:  "jarvisly"                -> (false, "")
 */
object JarvisWakeWordMatcher {
    private const val WAKE_WORD = "jarvis"
    private val wholeWordRegex = Pattern.compile("\\b$WAKE_WORD\\b", Pattern.CASE_INSENSITIVE)

    fun matches(text: String): Boolean {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return false
        return wholeWordRegex.matcher(cleaned).find()
    }

    fun extractCommand(text: String): Pair<Boolean, String> {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return false to ""
        val matcher = wholeWordRegex.matcher(cleaned)
        if (!matcher.find()) return false to ""

        // Require "jarvis" near the start (within first 3 words) to cut false positives
        // from casual mid-sentence mentions.
        val prefix = cleaned.substring(0, matcher.start()).trim()
        if (prefix.isNotEmpty() && prefix.split(Regex("\\s+")).size > 2) {
            return false to ""
        }

        val after = cleaned.substring(matcher.end())
            .trimStart(' ', ',', ':', '.', '!', '?', ';', '-', '\u2014', '\u2013')
            .trim()
        return true to after
    }

    fun isCommandOnlyWakeWord(text: String): Boolean {
        val (triggered, cmd) = extractCommand(text)
        return triggered && cmd.isEmpty()
    }

    fun normalizeForMatch(text: String): String = text.trim().lowercase(Locale.ROOT)
}

/**
 * Pure-Kotlin deterministic state machine for Android hands-free "Jarvis" listening.
 *
 * Enforces:
 * - Single-word "jarvis" trigger
 * - Both pause style and one-breath style command capture
 * - Echo guard: ignores audio while TTS/Sarvam is speaking and resumes ~500ms after playback ends
 */
class JarvisWakeWordStateMachine(
    val echoCooldownMs: Long = 500L,
    val silenceTimeoutMs: Long = 1300L,
    initialEnabled: Boolean = true
) {
    var enabled: Boolean = initialEnabled
        private set

    var state: JarvisWakeState = if (initialEnabled) JarvisWakeState.WAITING else JarvisWakeState.PAUSED
        private set

    private var speakingActive: Boolean = false
    private var echoResumeAtMs: Long = 0L

    fun setEnabled(newEnabled: Boolean): JarvisWakeState {
        enabled = newEnabled
        state = if (!enabled) {
            JarvisWakeState.PAUSED
        } else if (speakingActive) {
            JarvisWakeState.SPEAKING
        } else {
            JarvisWakeState.WAITING
        }
        return state
    }

    fun isEchoGuarded(nowMs: Long): Boolean {
        if (speakingActive) return true
        return nowMs < echoResumeAtMs
    }

    fun onSpeakingStarted(): JarvisWakeState {
        speakingActive = true
        echoResumeAtMs = Long.MAX_VALUE
        state = JarvisWakeState.SPEAKING
        return state
    }

    fun onSpeakingFinished(nowMs: Long): JarvisWakeState {
        speakingActive = false
        echoResumeAtMs = nowMs + echoCooldownMs
        if (echoCooldownMs <= 0L) {
            state = if (enabled) JarvisWakeState.WAITING else JarvisWakeState.PAUSED
        }
        return state
    }

    fun pollEchoResume(nowMs: Long): JarvisWakeState {
        if (!speakingActive && state == JarvisWakeState.SPEAKING && nowMs >= echoResumeAtMs) {
            state = if (enabled) JarvisWakeState.WAITING else JarvisWakeState.PAUSED
        }
        return state
    }

    fun handleTranscript(transcript: String, nowMs: Long): WakeAction {
        pollEchoResume(nowMs)
        if (!enabled || isEchoGuarded(nowMs)) return WakeAction.Ignore

        // If we are already awaiting the follow-up command after "Jarvis" pause style
        if (state == JarvisWakeState.LISTENING) {
            val cleaned = transcript.trim()
            if (cleaned.isEmpty()) return WakeAction.Ignore
            val stripped = JarvisWakeWordMatcher.extractCommand(cleaned).let { (hit, rest) ->
                if (hit && rest.isNotEmpty()) rest else cleaned
            }
            if (stripped.equals("jarvis", ignoreCase = true)) {
                return WakeAction.Ignore
            }
            state = JarvisWakeState.THINKING
            return WakeAction.DispatchText(stripped)
        }

        val (triggered, inlineCommand) = JarvisWakeWordMatcher.extractCommand(transcript)
        if (!triggered) return WakeAction.Ignore

        return if (inlineCommand.isNotEmpty()) {
            state = JarvisWakeState.THINKING
            WakeAction.DispatchText(inlineCommand)
        } else {
            state = JarvisWakeState.LISTENING
            WakeAction.AwaitCommand
        }
    }

    fun onTurnComplete(nowMs: Long): JarvisWakeState {
        if (isEchoGuarded(nowMs)) return state
        state = if (enabled) JarvisWakeState.WAITING else JarvisWakeState.PAUSED
        return state
    }
}
