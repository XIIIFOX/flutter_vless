package com.github.tfox.flutter_vless.xray.service

import android.app.ActivityManager
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.VpnService
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.github.tfox.flutter_vless.xray.core.XrayCoreManager
import com.github.tfox.flutter_vless.xray.dto.XrayConfig
import com.github.tfox.flutter_vless.xray.utils.AppConfigs
import org.junit.After
import org.junit.Before
import org.junit.Assert.*
import org.junit.Assume.assumeNotNull
import org.junit.Test
import org.junit.runner.RunWith
import java.io.BufferedInputStream
import java.io.DataInputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.TimeUnit

/** Uses tool/android_protection_fixture.py. The optional soak uses --soak. */
@RunWith(AndroidJUnit4::class)
class SessionRecoveryDeviceTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val manager get() = context.getSystemService(ConnectivityManager::class.java)
    private fun captured() = manager.getNetworkCapabilities(manager.activeNetwork)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true
    private fun snapshot() = XrayCoreManager.getProviderDebugSnapshot(context)
    private fun profile() = XrayConfig(REMARK = "Recovery test", V2RAY_FULL_JSON_CONFIG =
        """{"inbounds":[],"outbounds":[{"tag":"proxy","protocol":"socks","settings":{"address":"10.0.2.2","port":18080}}]}""")
    private fun start(value: XrayConfig = profile(), expectedCode: Int = 0) {
        assertNull(VpnService.prepare(context))
        val acknowledgement = java.util.concurrent.CountDownLatch(1)
        var result = -1
        context.startForegroundService(Intent(context, XrayVPNService::class.java)
            .putExtra("start_receiver", object : android.os.ResultReceiver(android.os.Handler(android.os.Looper.getMainLooper())) {
                override fun onReceiveResult(code: Int, data: android.os.Bundle?) { result = code; acknowledgement.countDown() }
            })
            .putExtra("COMMAND", AppConfigs.V2RAY_SERVICE_COMMANDS.START_SERVICE).putExtra("V2RAY_CONFIG", value))
        assertTrue("Native start acknowledgement", acknowledgement.await(15, TimeUnit.SECONDS))
        assertEquals("Native start result", expectedCode, result)
    }
    private fun await(description: String, predicate: () -> Boolean) {
        val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(45)
        while (System.nanoTime() < end) { if (predicate()) return; Thread.sleep(100) }
        fail("$description; events=${snapshot()}")
    }
    private fun directProbe(): String = Socket().use {
        it.soTimeout = 1500
        it.connect(InetSocketAddress("10.0.2.2", 18083), 500)
        it.getOutputStream().write("GET / HTTP/1.1\r\nHost: 10.0.2.2:18083\r\nConnection: close\r\n\r\n".toByteArray())
        it.getInputStream().bufferedReader().readText()
    }
    @After fun stop() {
        val acknowledgement = java.util.concurrent.CountDownLatch(1)
        var result = -1
        context.startService(Intent(context, XrayVPNService::class.java)
            .putExtra("stop_receiver", object : android.os.ResultReceiver(android.os.Handler(android.os.Looper.getMainLooper())) {
                override fun onReceiveResult(code: Int, data: android.os.Bundle?) { result = code; acknowledgement.countDown() }
            })
            .putExtra("COMMAND", AppConfigs.V2RAY_SERVICE_COMMANDS.STOP_SERVICE))
        assertTrue("Native stop acknowledgement", acknowledgement.await(15, TimeUnit.SECONDS))
        assertEquals("Native stop result", 0, result)
        await("Prior session fully stopped") { !captured() }
    }
    @Before fun stopPreviousSession() = stop()
    @Test fun bothNativeWorkerCrashesRetainTunAndNeverExposeTheDirectControl() {
        start(); await("initial ready") { snapshot().contains("CONNECTED") && captured() }
        assertTrue(directProbe().contains("flutter-vless-protected-host"))
        for (workerName in listOf("libxray.so", "libtun2socks.so")) {
            val leak = AtomicBoolean(false); val lostTun = AtomicBoolean(false); val sampling = AtomicBoolean(true)
            val sampler = Thread {
                while (sampling.get()) {
                    if (!captured()) lostTun.set(true)
                    if (runCatching { directProbe() }.getOrDefault("").contains("flutter-vless-direct-bypass")) leak.set(true)
                }
            }.apply { start() }
            try {
                val before = snapshot().split("CONNECTED").size
                assertEquals(0, ProcessBuilder("pkill", "-9", "-x", workerName).start().waitFor())
                await("worker recovery") { snapshot().contains("RECOVERING") && snapshot().split("CONNECTED").size > before }
                assertTrue(directProbe().contains("flutter-vless-protected-host"))
            } finally { sampling.set(false); sampler.join(2000) }
            assertFalse("TUN disappeared while workers recovered", lostTun.get())
            assertFalse("Control traffic escaped directly", leak.get())
        }
    }
    private data class WorkerIdentity(val pid: Int, val bootTicks: Long)

    private fun ownedWorker(executable: String, command: String?): WorkerIdentity {
        val lookup = ProcessBuilder("pidof", executable).start()
        assertTrue("Owned worker lookup completed", lookup.waitFor(2, TimeUnit.SECONDS))
        assertEquals(0, lookup.exitValue())
        val candidates = lookup.inputStream.bufferedReader().use { it.readText().trim().split(Regex("\\s+")).map(String::toInt) }
        return candidates.mapNotNull { pid ->
            runCatching {
                val state = java.io.File("/proc/$pid/status").useLines { lines ->
                    lines.single { it.startsWith("Uid:") }.substringAfter(':').trim().split(Regex("\\s+"))
                }
                val invocation = java.io.File("/proc/$pid/cmdline").readText().split('\u0000')
                if (state.first().toInt() != android.os.Process.myUid() || !invocation[0].endsWith("/$executable") ||
                    (command != null && invocation.getOrNull(1) != command)) return@runCatching null
                val stat = java.io.File("/proc/$pid/stat").readText().substringAfterLast(") ")
                WorkerIdentity(pid, stat.trim().split(' ')[19].toLong())
            }.getOrNull()
        }.single()
    }

    @Test fun pausedTunWorkerRecoversWithoutAnExitOrLossOfCapture() =
        verifyPausedWorkerRecovery("libtun2socks.so", null)

    @Test fun pausedCoreRecoversWithoutAnExitOrLossOfCapture() =
        verifyPausedWorkerRecovery("libxray.so", "run")

    private fun verifyPausedWorkerRecovery(executable: String, command: String?) {
        start(); await("initial ready") { snapshot().lineSequence().any { it == "CONNECTED" } && captured() }
        assertTrue(directProbe().contains("flutter-vless-protected-host"))
        val previousWorker = ownedWorker(executable, command)
        val previousConnectedEvents = snapshot().lineSequence().count { it == "CONNECTED" }
        val lostTun = AtomicBoolean(false)
        val escaped = AtomicBoolean(false)
        val samplerActive = AtomicBoolean(true)
        val sampler = Thread {
            while (samplerActive.get()) {
                if (!captured()) lostTun.set(true)
                if (runCatching { directProbe() }.getOrDefault("").contains("flutter-vless-direct-bypass"))
                    escaped.set(true)
                Thread.sleep(100)
            }
        }
        val started = android.os.SystemClock.elapsedRealtime()
        android.os.Process.sendSignal(previousWorker.pid, 19) // SIGSTOP leaves the child alive.
        try {
            await("worker stopped at its original PID") {
                val status = java.io.File("/proc/${previousWorker.pid}/status")
                status.useLines { lines ->
                    lines.any { it.startsWith("State:") && it.substringAfter(':').trimStart().startsWith("T") }
                }
            }
            assertTrue("Paused worker still owns the captured path", captured())
            assertEquals(previousWorker, ownedWorker(executable, command))
            assertFalse("Paused worker unexpectedly returned a payload",
                runCatching { directProbe() }.getOrDefault("").contains("flutter-vless-protected-host"))
            sampler.start()
            await("packet path recovery without worker exit as trigger") {
                val latest = snapshot().lineSequence().toList()
                latest.any { it.startsWith("RECOVERING") } &&
                    latest.count { it == "CONNECTED" } > previousConnectedEvents
            }
            val replacement = ownedWorker(executable, command)
            assertNotEquals(previousWorker, replacement)
            assertTrue(directProbe().contains("flutter-vless-protected-host"))
            android.util.Log.i("FlutterVlessRecoveryTest",
                "PausedWorkerRecovery elapsedMs=${android.os.SystemClock.elapsedRealtime() - started}")
        } finally {
            // Recover only our original process if the test stopped it and it
            // still exists. Never signal an unrelated worker or replacement.
            if (runCatching { ownedWorker(executable, command) }.getOrNull() == previousWorker)
                android.os.Process.sendSignal(previousWorker.pid, 18) // SIGCONT
            samplerActive.set(false)
            sampler.join(3000)
        }
        assertFalse("TUN disappeared while the paused worker recovered", lostTun.get())
        assertFalse("Control traffic escaped the VPN during recovery", escaped.get())
    }

    @Test fun positiveSustainedControlledVpnTraffic() {
        val requestedDuration = InstrumentationRegistry.getArguments().getString("durationSeconds")
        assumeNotNull(requestedDuration)
        val duration = requireNotNull(requestedDuration).toInt()
        require(duration in 10..600)
        start()
        await("initial ready") { snapshot().lineSequence().any { it == "CONNECTED" } && captured() }
        val initialGeneration = snapshot().lineSequence().count { it == "CONNECTED" }
        val initialFailures = snapshot().lineSequence().count(::isProbeFailure)
        val payload = ByteArray(1024 * 1024) { (it * 17 + it / 257).toByte() }
        val total = 5L * duration * payload.size
        val now = android.os.SystemClock.elapsedRealtime()
        android.util.Log.i("FlutterVlessRecoveryTest", "SustainedStart seconds=$duration startAt=$now")
        Socket().use { socket ->
            socket.soTimeout = 5000
            socket.connect(InetSocketAddress("10.0.2.2", 18083), 1500)
            socket.outputStream.write("GET /bulkstream/$duration HTTP/1.1\r\nHost: 10.0.2.2:18083\r\nConnection: close\r\n\r\n".toByteArray())
            val incoming = BufferedInputStream(socket.inputStream)
            val header = StringBuilder()
            while (!header.endsWith("\r\n\r\n")) {
                val byte = incoming.read()
                check(byte >= 0 && header.length < 4096) { "Invalid fixture response" }
                header.append(byte.toChar())
            }
            check(header.startsWith("HTTP/1.1 200 ") && header.contains("Content-Length: $total")) {
                "Unexpected fixture response receipt"
            }
            val response = ByteArray(payload.size)
            val body = DataInputStream(incoming)
            repeat(5 * duration) { index ->
                body.readFully(response)
                val verifiedBytes = (index + 1).toLong() * payload.size
                assertTrue("Payload mismatch at receipt of $verifiedBytes bytes", response.contentEquals(payload))
                assertTrue("VPN capture lost at receipt of $verifiedBytes bytes", captured())
                if ((index + 1) % 50 == 0) android.util.Log.i("FlutterVlessRecoveryTest",
                    "SustainedProgress verifiedBytes=$verifiedBytes")
            }
            check(incoming.read() == -1) { "Excess fixture data" }
        }
        val elapsed = android.os.SystemClock.elapsedRealtime() - now
        val events = snapshot()
        val completed = events.lineSequence().count { it == "CONNECTED" }
        android.util.Log.i("FlutterVlessRecoveryTest",
            "SustainedDone elapsedMs=$elapsed sessions=1 bytes=$total readyGenerations=$initialGeneration/$completed")
        assertEquals("Unexpected worker recovery during known-good traffic", initialGeneration, completed)
        assertEquals("Periodic readiness failure during known-good traffic",
            initialFailures, events.lineSequence().count(::isProbeFailure))
        assertTrue(captured())
    }

    private fun isProbeFailure(event: String): Boolean =
        event.startsWith("AUTH_PROBE_FAILED") || event.startsWith("PATH_PROBE_FAILED")

    @Test fun invalidReplacementPreservesActiveSessionAndStopDisarmsSystemRestore() {
        start(profile().apply { BLOCKED_APPS.add("com.fluttervless.uninstalled.exclusion") }); await("initial ready") { snapshot().contains("CONNECTED") && captured() }
        start(profile().apply { V2RAY_FULL_JSON_CONFIG = """{"inbounds":[],"outbounds":[{"protocol":"unsupported-canary"}]}""" }, expectedCode = 1)
        await("replacement rejection") { snapshot().contains("CONFIG_REJECTED") }
        assertTrue(captured()); assertTrue(directProbe().contains("flutter-vless-protected-host"))
        stop(); await("explicit stop") { !captured() }
        context.startForegroundService(Intent(context, XrayVPNService::class.java))
        await("system restore disarmed") { snapshot().contains("PROFILE_UNAVAILABLE") }
        Thread.sleep(1500)
        assertFalse(captured())
    }
    @Test fun wholeServiceCrashRestoresAuthorizedEncryptedProfile() {
        start(); await("initial ready") { snapshot().contains("CONNECTED") && captured() }
        val service = context.getSystemService(ActivityManager::class.java).runningAppProcesses.first {
            it.processName == "${context.packageName}:RunSoLibXrayDaemon"
        }
        val oldFiles = context.noBackupFilesDir.listFiles().orEmpty().filter { it.name.startsWith("xray-") || it.name.startsWith("tun-") }
        assertEquals(2, oldFiles.size)
        android.os.Process.killProcess(service.pid)
        // Android START_STICKY delivers a null Intent; request system-style startup if restart is delayed.
        Thread.sleep(1000)
        context.startForegroundService(Intent(context, XrayVPNService::class.java))
        await("authorized service restore") { snapshot().contains("CONNECTED") && captured() && runCatching { directProbe().contains("flutter-vless-protected-host") }.getOrDefault(false) }
        assertTrue(snapshot().contains("CONNECTED"))
        oldFiles.forEach { assertFalse("Abandoned service config must be removed after restore", it.exists()) }
    }
}
