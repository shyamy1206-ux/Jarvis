package com.jarvis.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

class LocalBrainManagerTest {

    private fun createTempModelFile(): File {
        val f = File.createTempFile("test-model-", ".litertlm")
        f.writeText("fake-weights")
        f.deleteOnExit()
        return f
    }

    @Test
    fun allOperationsRunOnSingleDedicatedWorkerThreadAndCloseRunsOnce() {
        val threadsUsed = CopyOnWriteArrayList<String>()
        val events = CopyOnWriteArrayList<String>()
        val engineCloseCount = AtomicInteger(0)
        val convCloseCount = AtomicInteger(0)

        val factory = LocalEngineFactory { _, _ ->
            object : LocalEngineHandle {
                override val backendLabel = "CPU"

                override fun initialize() {
                    threadsUsed.add(Thread.currentThread().name)
                    events.add("engine.initialize")
                }

                override fun createConversation(): LocalConversationHandle {
                    threadsUsed.add(Thread.currentThread().name)
                    events.add("engine.createConversation")
                    return object : LocalConversationHandle {
                        override fun sendMessageAsync(
                            prompt: String,
                            onChunk: (String) -> Unit,
                            onDone: () -> Unit,
                            onError: (Throwable) -> Unit
                        ) {
                            threadsUsed.add(Thread.currentThread().name)
                            events.add("conv.send")
                            onChunk("ok")
                            onDone()
                        }

                        override fun cancelProcess() {
                            threadsUsed.add(Thread.currentThread().name)
                            events.add("conv.cancel")
                        }

                        override fun close() {
                            threadsUsed.add(Thread.currentThread().name)
                            events.add("conv.close")
                            convCloseCount.incrementAndGet()
                        }
                    }
                }

                override fun close() {
                    threadsUsed.add(Thread.currentThread().name)
                    events.add("engine.close")
                    engineCloseCount.incrementAndGet()
                }
            }
        }

        val model = createTempModelFile()
        val manager = LocalBrainManager(
            engineFactory = factory,
            preferGpu = false,
            workerThreadName = "test-litertlm-single"
        )

        val initRes = manager.initializeAsync(model.absolutePath).get(5, TimeUnit.SECONDS)
        assertTrue(initRes.isSuccess)
        assertEquals(LocalBrainState.READY, manager.state.value)

        val doneLatch = CountDownLatch(1)
        val accepted = manager.streamReply("hi", object : LocalStreamListener {
            override fun onToken(chunk: String, accumulated: String) = Unit
            override fun onCompleted(fullText: String, cancelled: Boolean) {
                doneLatch.countDown()
            }
            override fun onError(error: Throwable) = Unit
        })
        assertTrue(accepted)
        assertTrue(doneLatch.await(5, TimeUnit.SECONDS))

        // Call close() concurrently from multiple threads; native close must happen at most once.
        val pool = Executors.newFixedThreadPool(4)
        val closeLatch = CountDownLatch(4)
        repeat(4) {
            pool.execute {
                try {
                    manager.close()
                } finally {
                    closeLatch.countDown()
                }
            }
        }
        assertTrue(closeLatch.await(5, TimeUnit.SECONDS))
        pool.shutdown()

        assertEquals(1, convCloseCount.get())
        assertEquals(1, engineCloseCount.get())
        assertEquals(LocalBrainState.CLOSED, manager.state.value)
        assertTrue("Expected all calls on one worker thread, got $threadsUsed", threadsUsed.isNotEmpty())
        assertEquals(setOf("test-litertlm-single"), threadsUsed.toSet())
    }

    @Test
    fun closeIsNeverCalledWhenInitializeFails() {
        val closeCalls = AtomicInteger(0)
        val factory = LocalEngineFactory { _, useGpu ->
            object : LocalEngineHandle {
                override val backendLabel = if (useGpu) "GPU" else "CPU"
                override fun initialize() {
                    throw RuntimeException("Init failed on $backendLabel")
                }
                override fun createConversation(): LocalConversationHandle {
                    throw AssertionError("Should not create conversation after failed init")
                }
                override fun close() {
                    closeCalls.incrementAndGet()
                }
            }
        }

        val model = createTempModelFile()
        val manager = LocalBrainManager(engineFactory = factory, preferGpu = true)

        val initRes = manager.initializeAsync(model.absolutePath).get(5, TimeUnit.SECONDS)
        assertTrue(initRes.isFailure)
        assertEquals(LocalBrainState.FAILED, manager.state.value)

        manager.close()
        manager.close()

        assertEquals(0, closeCalls.get())
        assertEquals(LocalBrainState.CLOSED, manager.state.value)
    }

    @Test
    fun gpuFailureFallsBackToCpuWithoutClosingFailedGpuEngine() {
        val gpuCloseCalls = AtomicInteger(0)
        val cpuCloseCalls = AtomicInteger(0)
        val factory = LocalEngineFactory { _, useGpu ->
            if (useGpu) {
                object : LocalEngineHandle {
                    override val backendLabel = "GPU"
                    override fun initialize() {
                        throw RuntimeException("OpenCL unavailable")
                    }
                    override fun createConversation(): LocalConversationHandle = error("unused")
                    override fun close() {
                        gpuCloseCalls.incrementAndGet()
                    }
                }
            } else {
                object : LocalEngineHandle {
                    override val backendLabel = "CPU"
                    override fun initialize() = Unit
                    override fun createConversation(): LocalConversationHandle =
                        object : LocalConversationHandle {
                            override fun sendMessageAsync(
                                prompt: String,
                                onChunk: (String) -> Unit,
                                onDone: () -> Unit,
                                onError: (Throwable) -> Unit
                            ) = onDone()
                            override fun cancelProcess() = Unit
                            override fun close() = Unit
                        }
                    override fun close() {
                        cpuCloseCalls.incrementAndGet()
                    }
                }
            }
        }

        val model = createTempModelFile()
        val manager = LocalBrainManager(engineFactory = factory, preferGpu = true)
        val res = manager.initializeAsync(model.absolutePath).get(5, TimeUnit.SECONDS)

        assertTrue(res.isSuccess)
        assertEquals("CPU", res.getOrNull())
        assertEquals("CPU", manager.activeBackend.value)

        manager.close()
        assertEquals(0, gpuCloseCalls.get())
        assertEquals(1, cpuCloseCalls.get())
    }

    @Test
    fun closeCancelsActiveStreamBeforeClosingConversationAndEngine() {
        val events = CopyOnWriteArrayList<String>()
        val streamStarted = CountDownLatch(1)
        val nativeExecutor = Executors.newSingleThreadExecutor()
        val activeOnDone = AtomicReference<(() -> Unit)?>(null)

        val factory = LocalEngineFactory { _, _ ->
            object : LocalEngineHandle {
                override val backendLabel = "CPU"
                override fun initialize() = Unit
                override fun createConversation(): LocalConversationHandle {
                    return object : LocalConversationHandle {
                        override fun sendMessageAsync(
                            prompt: String,
                            onChunk: (String) -> Unit,
                            onDone: () -> Unit,
                            onError: (Throwable) -> Unit
                        ) {
                            activeOnDone.set(onDone)
                            events.add("stream.start")
                            streamStarted.countDown()
                        }

                        override fun cancelProcess() {
                            events.add("conv.cancel")
                            nativeExecutor.execute {
                                activeOnDone.get()?.invoke()
                            }
                        }

                        override fun close() {
                            events.add("conv.close")
                        }
                    }
                }

                override fun close() {
                    events.add("engine.close")
                }
            }
        }

        val model = createTempModelFile()
        val manager = LocalBrainManager(engineFactory = factory, preferGpu = false)
        assertTrue(manager.initializeAsync(model.absolutePath).get(5, TimeUnit.SECONDS).isSuccess)

        val completedCancelled = CountDownLatch(1)
        var wasCancelled = false
        manager.streamReply("Tell a long story", object : LocalStreamListener {
            override fun onToken(chunk: String, accumulated: String) = Unit
            override fun onCompleted(fullText: String, cancelled: Boolean) {
                wasCancelled = cancelled
                completedCancelled.countDown()
            }
            override fun onError(error: Throwable) = Unit
        })
        assertTrue(streamStarted.await(5, TimeUnit.SECONDS))
        assertEquals(LocalBrainState.STREAMING, manager.state.value)

        manager.close()
        nativeExecutor.shutdown()

        assertTrue(completedCancelled.await(5, TimeUnit.SECONDS))
        assertTrue(wasCancelled)
        assertFalse(events.isEmpty())
        val cancelIdx = events.indexOf("conv.cancel")
        val convCloseIdx = events.indexOf("conv.close")
        val engCloseIdx = events.indexOf("engine.close")
        assertTrue("Expected cancel before conv.close: $events", cancelIdx in 0 until convCloseIdx)
        assertTrue("Expected conv.close before engine.close: $events", convCloseIdx < engCloseIdx)
    }
}
