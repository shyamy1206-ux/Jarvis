package com.jarvis.agent

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HybridRouterTest {

    private class FakeLaptopClient(
        var healthy: Boolean = false,
        var commandResult: Result<String> = Result.success("Reply from laptop"),
        var syncHandler: (OfflineNote) -> Boolean = { true }
    ) : LaptopBrainClient {
        val sentCommands = mutableListOf<String>()
        val syncedNotes = mutableListOf<OfflineNote>()

        override suspend fun checkHealth(): Boolean = healthy

        override suspend fun sendCommand(text: String, sessionId: String): Result<String> {
            sentCommands.add(text)
            return commandResult
        }

        override suspend fun syncNote(note: OfflineNote): Boolean {
            return if (syncHandler(note)) {
                syncedNotes.add(note)
                true
            } else {
                false
            }
        }
    }

    private class FakeLocalBrainClient(
        var ready: Boolean = true,
        var chunks: List<String> = listOf("Hello ", "from ", "phone.")
    ) : LocalBrainClient {
        val prompts = mutableListOf<String>()
        var cancelCount = 0

        override fun isReady(): Boolean = ready

        override fun streamReply(prompt: String, listener: LocalStreamListener): Boolean {
            prompts.add(prompt)
            val sb = StringBuilder()
            for (c in chunks) {
                sb.append(c)
                listener.onToken(c, sb.toString())
            }
            listener.onCompleted(sb.toString(), cancelled = false)
            return true
        }

        override fun cancelGeneration() {
            cancelCount++
        }
    }

    private class FakeOfflineActionHandler : OfflineActionHandler {
        val openedApps = mutableListOf<String>()
        val alarms = mutableListOf<Triple<Int, Int, String>>()
        val ringerModes = mutableListOf<RingerTarget>()

        override fun openApp(appName: String): Result<String> {
            openedApps.add(appName)
            return Result.success("Opened $appName offline.")
        }

        override fun setAlarm(hour: Int, minute: Int, label: String): Result<String> {
            alarms.add(Triple(hour, minute, label))
            return Result.success(String.format("Alarm set for %02d:%02d (%s).", hour, minute, label))
        }

        override fun setRingerMode(target: RingerTarget): Result<String> {
            ringerModes.add(target)
            return Result.success("Phone ringer set to ${target.label}.")
        }
    }

    @Test
    fun routesOnlineWhenLaptopReachable() = runTest {
        val laptop = FakeLaptopClient(healthy = true, commandResult = Result.success("Laptop says hi"))
        val local = FakeLocalBrainClient()
        val actions = FakeOfflineActionHandler()
        val store = InMemoryOfflineNoteStore()
        val router = HybridRouter(laptop, local, actions, store) { true }

        val outcome = router.routeCommand("What is my calendar today?")

        assertEquals(RoutingMode.ONLINE_LAPTOP_BRAIN, outcome.modeUsed)
        assertEquals("Laptop says hi", outcome.replyText)
        assertEquals(RoutingMode.ONLINE_LAPTOP_BRAIN.badgeText, router.uiState.value.badgeText)
        assertTrue(router.uiState.value.isOnline)
        assertEquals(listOf("What is my calendar today?"), laptop.sentCommands)
        assertTrue(local.prompts.isEmpty())
    }

    @Test
    fun switchesToOfflinePhoneBrainWhenAirplaneModeOn() = runTest {
        val laptop = FakeLaptopClient(healthy = true)
        val local = FakeLocalBrainClient(ready = true, chunks = listOf("Offline ", "answer."))
        val actions = FakeOfflineActionHandler()
        val store = InMemoryOfflineNoteStore()
        val router = HybridRouter(laptop, local, actions, store) { false }

        val streamed = mutableListOf<String>()
        val outcome = router.routeCommand("Summarize photosynthesis") { _, acc -> streamed.add(acc) }

        assertEquals(RoutingMode.OFFLINE_PHONE_BRAIN, outcome.modeUsed)
        assertEquals("Offline Phone Brain", router.uiState.value.badgeText)
        assertFalse(router.uiState.value.isOnline)
        assertEquals("Offline answer.", outcome.replyText)
        assertEquals(listOf("Offline ", "Offline answer."), streamed)
        assertTrue(laptop.sentCommands.isEmpty())
    }

    @Test
    fun fallsBackToOfflineWhenLaptopFailsMidRequest() = runTest {
        val laptop = FakeLaptopClient(
            healthy = true,
            commandResult = Result.failure(IllegalStateException("Tailscale timeout"))
        )
        val local = FakeLocalBrainClient(ready = true, chunks = listOf("Fallback reply"))
        val actions = FakeOfflineActionHandler()
        val store = InMemoryOfflineNoteStore()
        val router = HybridRouter(laptop, local, actions, store) { true }

        val outcome = router.routeCommand("Tell me a joke")

        assertEquals(RoutingMode.OFFLINE_PHONE_BRAIN, outcome.modeUsed)
        assertEquals("Offline Phone Brain", router.uiState.value.badgeText)
        assertEquals("Fallback reply", outcome.replyText)
    }

    @Test
    fun offlineSafeIntentsExecuteWithoutModelLoaded() = runTest {
        val laptop = FakeLaptopClient(healthy = false)
        val local = FakeLocalBrainClient(ready = false)
        val actions = FakeOfflineActionHandler()
        val store = InMemoryOfflineNoteStore()
        val router = HybridRouter(laptop, local, actions, store) { false }

        val openRes = router.routeCommand("open youtube")
        assertTrue(openRes.handledByLocalIntent)
        assertNull(openRes.error)
        assertEquals(listOf("youtube"), actions.openedApps)

        val alarmRes = router.routeCommand("set alarm for 7:30 am morning run")
        assertTrue(alarmRes.handledByLocalIntent)
        assertNull(alarmRes.error)
        assertEquals(listOf(Triple(7, 30, "morning run")), actions.alarms)

        val vibrateRes = router.routeCommand("vibrate")
        assertTrue(vibrateRes.handledByLocalIntent)
        val silentRes = router.routeCommand("put phone on silent")
        assertTrue(silentRes.handledByLocalIntent)
        assertEquals(listOf(RingerTarget.VIBRATE, RingerTarget.SILENT), actions.ringerModes)

        val noteRes = router.routeCommand("save note: buy milk after flight")
        assertTrue(noteRes.handledByLocalIntent)
        assertEquals(1, store.listPending().size)
        assertEquals("buy milk after flight", store.listPending().first().text)
        assertEquals(1, router.uiState.value.pendingNotesCount)
    }

    @Test
    fun queuedOfflineNotesAutoSyncOnReconnect() = runTest {
        var hasNetwork = false
        val laptop = FakeLaptopClient(healthy = false)
        val local = FakeLocalBrainClient(ready = false)
        val actions = FakeOfflineActionHandler()
        val store = InMemoryOfflineNoteStore()
        val router = HybridRouter(laptop, local, actions, store) { hasNetwork }

        // Save two notes while offline.
        router.routeCommand("save note: offline idea 1")
        router.routeCommand("note: offline idea 2")
        assertEquals(2, router.uiState.value.pendingNotesCount)
        assertEquals(0, laptop.syncedNotes.size)

        // Reconnect Wi-Fi/Tailscale + laptop Brain comes online.
        hasNetwork = true
        laptop.healthy = true
        val newMode = router.refreshConnectivityAndSync()

        assertEquals(RoutingMode.ONLINE_LAPTOP_BRAIN, newMode)
        assertEquals(2, laptop.syncedNotes.size)
        assertEquals(0, store.listPending().size)
        assertEquals(0, router.uiState.value.pendingNotesCount)
        assertEquals("Synced 2 offline note(s) to Laptop Brain.", router.uiState.value.lastSyncSummary)
    }

    @Test
    fun partialNoteSyncFailureRetainsRemainingNotes() = runTest {
        var allowCount = 1
        val laptop = FakeLaptopClient(
            healthy = true,
            syncHandler = {
                if (allowCount > 0) {
                    allowCount--
                    true
                } else {
                    false
                }
            }
        )
        val local = FakeLocalBrainClient()
        val actions = FakeOfflineActionHandler()
        val store = InMemoryOfflineNoteStore()
        val router = HybridRouter(laptop, local, actions, store) { true }

        store.enqueue(OfflineNote(id = "n1", text = "first note", createdAtMs = 1L))
        store.enqueue(OfflineNote(id = "n2", text = "second note", createdAtMs = 2L))

        val syncedFirstPass = router.syncPendingNotes()
        assertEquals(1, syncedFirstPass)
        assertEquals(1, store.listPending().size)
        assertEquals("n2", store.listPending().first().id)

        // Retry when laptop accepts the second note.
        allowCount = 1
        val syncedSecondPass = router.syncPendingNotes()
        assertEquals(1, syncedSecondPass)
        assertEquals(0, store.listPending().size)
        assertEquals(0, router.uiState.value.pendingNotesCount)
    }

    @Test
    fun parserHandlesTimeAndNoteVariants() {
        val midnight = OfflineIntentParser.parse("set alarm 12:05 am") as? ParsedOfflineIntent.SetAlarm
        assertNotNull(midnight)
        assertEquals(0, midnight!!.hour)
        assertEquals(5, midnight.minute)

        val noon = OfflineIntentParser.parse("alarm 12 pm lunch") as? ParsedOfflineIntent.SetAlarm
        assertNotNull(noon)
        assertEquals(12, noon!!.hour)
        assertEquals("lunch", noon.label)

        val evening = OfflineIntentParser.parse("set an alarm for 6:45 pm gym") as? ParsedOfflineIntent.SetAlarm
        assertNotNull(evening)
        assertEquals(18, evening!!.hour)
        assertEquals(45, evening.minute)

        val note = OfflineIntentParser.parse("take a note check battery pack") as? ParsedOfflineIntent.SaveNote
        assertNotNull(note)
        assertEquals("check battery pack", note!!.text)

        assertNull(OfflineIntentParser.parse("explain quantum entanglement in two lines"))
    }

    @Test
    fun httpBaseNormalizationConvertsWsUrls() {
        assertEquals(
            "http://100.64.0.10:8000",
            HttpLaptopBrainClient.buildHttpBase("ws://100.64.0.10:8000/ws/agent")
        )
        assertEquals(
            "https://brain.example.ts.net",
            HttpLaptopBrainClient.buildHttpBase("wss://brain.example.ts.net/ws/agent")
        )
        assertNull(HttpLaptopBrainClient.buildHttpBase(""))
    }
}
