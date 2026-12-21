package com.jarvis.agent

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class Wave3QueueBatteryAndLiveTest {

    @Test
    fun pendingTaskQueueSavesOfflineAndReplaysFifoOnWake() = runTest {
        val store = InMemoryPendingTaskStore()
        val manager = PendingTaskQueueManager(store)

        val t1 = manager.enqueue("Open VS Code", "phone-1", "Connection refused")
        val t2 = manager.enqueue("Run diagnostics", "phone-1", "Timed out")
        assertEquals(STATUS_QUEUED_PC_ASLEEP, t1.status)
        assertEquals(2, manager.tasks.value.size)
        assertTrue(PendingTaskQueueManager.isPcUnreachableError("Failed to connect to 192.168.1.5"))
        assertTrue(PendingTaskQueueManager.isPcUnreachableError("PC Brain HTTP 503"))
        assertFalse(PendingTaskQueueManager.isPcUnreachableError("Invalid argument"))

        // If PC drops after first task, second task stays safely queued
        val executed = mutableListOf<String>()
        var callCount = 0
        val partial = manager.replayPendingTasks { task ->
            callCount++
            if (callCount == 1) {
                executed.add(task.commandText)
                JarvisCommandResult(ok = true, replyText = "Done")
            } else {
                JarvisCommandResult(ok = false, replyText = "", error = "Connection refused")
            }
        }
        assertEquals(1, partial.completed)
        assertEquals(1, partial.remaining)
        assertTrue(partial.stoppedOnOfflineError)
        assertEquals(listOf("Open VS Code"), executed)
        assertEquals(t2.id, manager.tasks.value.single().id)

        // When PC wakes again, remaining task runs and queue empties
        val full = manager.replayPendingTasks { task ->
            executed.add(task.commandText)
            JarvisCommandResult(ok = true, replyText = "Healthy")
        }
        assertEquals(1, full.completed)
        assertEquals(0, full.remaining)
        assertFalse(full.stoppedOnOfflineError)
        assertEquals(listOf("Open VS Code", "Run diagnostics"), executed)
        assertTrue(manager.tasks.value.isEmpty())
    }

    @Test
    fun batteryPolicySlowsScreenOffAndPausesOnBatterySaver() {
        assertEquals(
            BatteryPolicy.PING_INTERVAL_SCREEN_ON_SEC,
            BatteryPolicy.resolveHeartbeatIntervalSeconds(screenOn = true, batterySaverOn = false)
        )
        assertEquals(
            BatteryPolicy.PING_INTERVAL_SCREEN_OFF_SEC,
            BatteryPolicy.resolveHeartbeatIntervalSeconds(screenOn = false, batterySaverOn = false)
        )
        assertTrue(
            BatteryPolicy.PING_INTERVAL_SCREEN_OFF_SEC > BatteryPolicy.PING_INTERVAL_SCREEN_ON_SEC
        )
        // Battery Saver pauses polling unless explicitly woken by Widget/Tile/Assistant
        assertNull(
            BatteryPolicy.resolveHeartbeatIntervalSeconds(
                screenOn = true,
                batterySaverOn = true,
                wakeOverrideActive = false
            )
        )
        assertEquals(
            BatteryPolicy.PING_INTERVAL_SCREEN_ON_SEC,
            BatteryPolicy.resolveHeartbeatIntervalSeconds(
                screenOn = true,
                batterySaverOn = true,
                wakeOverrideActive = true
            )
        )
    }

    @Test
    fun liveCoachRejectsRetiredModelsAndBuildsLiveUrl() {
        assertEquals("gemini-live-1", LiveCoachConfig.normalizeModel(null))
        assertEquals("gemini-live-1", LiveCoachConfig.normalizeModel("gemini-2.0-flash-live-001"))
        assertEquals("gemini-live-1", LiveCoachConfig.normalizeModel("gemini-2.5-flash-live-preview"))
        assertEquals(
            "ws://192.168.1.42:8000/ws/live?model=gemini-live-1",
            JarvisEndpoints.buildLiveWsUrl("http://192.168.1.42:8000", "gemini-2.5-flash-preview-live")
        )
        assertEquals(
            "wss://jarvis.tailnet.ts.net/ws/live?model=gemini-live-1",
            JarvisEndpoints.buildLiveWsUrl("https://jarvis.tailnet.ts.net", "gemini-live-1")
        )
    }

    @Test
    fun queueOnlyTargetsExplicitPcCommandsAndFormatsRealErrors() {
        assertFalse(PendingTaskQueueManager.isExplicitPcControlCommand("hello Jarvis"))
        assertFalse(PendingTaskQueueManager.isExplicitPcControlCommand("how are you today?"))
        assertTrue(PendingTaskQueueManager.isExplicitPcControlCommand("open notepad on my laptop"))
        assertTrue(PendingTaskQueueManager.isExplicitPcControlCommand("turn my laptop to sleep"))
        assertTrue(PendingTaskQueueManager.isExplicitPcControlCommand("lock my pc"))

        assertTrue(PendingTaskQueueManager.isNoPcAgentOnlineReply("No PC agent is currently online."))
        assertFalse(PendingTaskQueueManager.isNoPcAgentOnlineReply("Hello! How can I help you today?"))

        assertEquals(
            "Wrong Auth Token in Settings",
            PendingTaskQueueManager.describeUnreachableReason("PC Brain HTTP 401")
        )
        assertTrue(
            PendingTaskQueueManager.describeUnreachableReason("failed to connect to /10.164.205.18:8000")
                .contains("Tailscale", ignoreCase = true)
        )
        assertTrue(
            PendingTaskQueueManager.describeUnreachableReason("Connection refused")
                .contains("refused", ignoreCase = true)
        )
    }
}
