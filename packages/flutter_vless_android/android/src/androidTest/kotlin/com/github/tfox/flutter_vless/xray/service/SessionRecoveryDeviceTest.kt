package com.github.tfox.flutter_vless.xray.service

import android.app.ActivityManager
import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.VpnService
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.system.Os
import android.system.OsConstants
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.github.tfox.flutter_vless.xray.core.XrayCoreManager
import com.github.tfox.flutter_vless.xray.dto.XrayConfig
import com.github.tfox.flutter_vless.xray.utils.AppConfigs
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Before
import org.junit.Assert.*
import org.junit.Assume.assumeNotNull
import org.junit.Test
import org.junit.runner.RunWith
import java.io.BufferedInputStream
import java.io.ByteArrayInputStream
import java.io.DataInputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.TrustManagerFactory
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.TimeUnit

// Linux UAPI linux/tcp.h. Android's public OsConstants does not expose this option.
private const val LINUX_TCP_MAXSEG: Int = 2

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

    private class LocalVlessFixture(encoded: String) {
        private val data = JSONObject(String(android.util.Base64.decode(encoded, android.util.Base64.URL_SAFE), Charsets.UTF_8))
        val transport = data.getString("transport")
        val token = data.getString("token")
        private val peer = data.getJSONObject("outbound")
        private val settings = peer.getJSONObject("settings")
        private val stream = peer.getJSONObject("streamSettings")
        private val host = "protocol-fixture.invalid"

        init {
            val (network, security) = when (transport) {
                "vless-raw-reality-vision" -> "raw" to "reality"
                "vless-websocket-tls" -> "ws" to "tls"
                "vless-xhttp-h2-tls" -> "xhttp" to "tls"
                else -> error("Invalid local VLESS transport")
            }
            require(peer.getString("protocol") == "vless" && settings.getString("address") == "10.0.2.2")
            val settingKeys = setOf("address", "port", "id", "encryption") +
                (if (security == "reality") setOf("flow") else emptySet())
            require(settings.keys().asSequence().toSet() == settingKeys && settings.getString("encryption") == "none")
            require(settings.getInt("port") in 1024..65535 && settings.getInt("port") != 18083)
            val securityKey = security + "Settings"
            val streamKeys = setOf("network", "security", securityKey) +
                (if (network == "raw") emptySet() else setOf(network + "Settings"))
            require(peer.keys().asSequence().toSet() == setOf("protocol", "settings", "streamSettings"))
            require(stream.keys().asSequence().toSet() == streamKeys)
            require(stream.getString("network") == network && stream.getString("security") == security)
            require(stream.getJSONObject(securityKey).getString("serverName") == host)
            require(settings.optString("flow") == if (security == "reality") "xtls-rprx-vision" else "")
            if (network != "raw") {
                val expected = if (network == "xhttp") setOf("path", "mode") else setOf("path")
                require(stream.getJSONObject(network + "Settings").keys().asSequence().toSet() == expected)
            }
            require(token.matches(Regex("[0-9a-f]{32}")))
        }

        fun config(): XrayConfig {
            val outbound = JSONObject(peer.toString()).put("tag", "owned-vless")
            val route = JSONObject().put("type", "field").put("ip", JSONArray().put("10.0.2.2/32"))
                .put("port", "18083").put("network", "tcp").put("outboundTag", "owned-vless")
            val config = JSONObject().put("inbounds", JSONArray())
                .put("outbounds", JSONArray().put(JSONObject().put("protocol", "blackhole")).put(outbound))
                .put("routing", JSONObject().put("domainStrategy", "AsIs").put("rules", JSONArray().put(route)))
            return XrayConfig(REMARK = "Owned VLESS test", V2RAY_FULL_JSON_CONFIG = config.toString())
        }

        // A second socket distinguishes one stalled stream from a currently
        // unreachable tunnel. This diagnostic never changes the original verdict.
        fun checkFreshStream(port: Int): String {
            val expected = ("HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: ${token.length}\r\n\r\n" + token)
                .toByteArray(Charsets.US_ASCII)
            return try {
                Socket().use { raw ->
                    raw.connect(InetSocketAddress("10.0.2.2", port), 1500)
                    secure(raw).use { tls ->
                        tls.outputStream.write("GET /bulk-health HTTP/1.1\r\nHost: 10.0.2.2:18083\r\nConnection: close\r\n\r\n"
                            .toByteArray(Charsets.US_ASCII))
                        val response = ByteArray(expected.size)
                        DataInputStream(tls.inputStream).readFully(response)
                        if (response.contentEquals(expected) && tls.inputStream.read() == -1) "verified" else "unexpected"
                    }
                }
            } catch (error: Exception) {
                error.javaClass.simpleName
            }
        }

        fun directOriginPort(): Int = data.getInt("originPort").also {
            require(it in 1024..65535 && it != 18083 && it != settings.getInt("port"))
        }

        private val tlsFactory by lazy {
            val der = android.util.Base64.decode(data.getString("certificate"), android.util.Base64.DEFAULT)
            val cert = CertificateFactory.getInstance("X.509").generateCertificate(ByteArrayInputStream(der))
            val anchors = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
                load(null, null)
                setCertificateEntry("origin", cert)
            }
            val trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply {
                init(anchors)
            }
            val context = SSLContext.getInstance("TLS").apply { init(null, trust.trustManagers, null) }
            context.socketFactory
        }

        fun secure(connected: Socket): SSLSocket {
            val tls = tlsFactory.createSocket(connected, host, 18083, true) as SSLSocket
            tls.enabledProtocols = arrayOf("TLSv1.3")
            tls.sslParameters = tls.sslParameters.apply {
                endpointIdentificationAlgorithm = "HTTPS"
                serverNames = listOf(SNIHostName(host))
            }
            tls.soTimeout = 5000
            return tls
        }
    }

    private fun awaitVlessHost() {
        val alias = java.net.InetAddress.getByAddress(byteArrayOf(10, 0, 2, 2))
        awaitOwnedHost(
            path = {
                val active = manager.activeNetwork
                val caps = active?.let(manager::getNetworkCapabilities)
                val link = active?.let(manager::getLinkProperties)
                HostPath(
                    active = caps != null,
                    vpn = caps?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true,
                    ipv4 = link?.routes?.any { it.type == android.net.RouteInfo.RTN_UNICAST && it.matches(alias) } == true,
                    wifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true,
                    cellular = caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true,
                    validated = caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true
                )
            },
            probe = ::directProbe,
            unreachable = { failure ->
                val cause = generateSequence<Throwable>(failure) { it.cause }
                    .filterIsInstance<android.system.ErrnoException>().firstOrNull()
                when (cause?.errno) {
                    OsConstants.ENETUNREACH -> "ENETUNREACH"
                    OsConstants.EHOSTUNREACH -> "EHOSTUNREACH"
                    else -> null
                }
            },
            log = { android.util.Log.i("FlutterVlessRecoveryTest", it) }
        )
    }

    // Read the active guest interface itself, independently of the builder and worker config.
    private fun observedMtu(trial: String): String {
        val link = requireNotNull(manager.getLinkProperties(manager.activeNetwork))
        val name = requireNotNull(link.interfaceName)
        val device = requireNotNull(java.net.NetworkInterface.getByName(name))
        val mtu = device.getMTU()
        check(captured() && name.matches(Regex("tun[0-9]+")) && device.index > 0)
        check(mtu == trial.substringAfterLast('-').toInt()) { "Unexpected VPN interface MTU $mtu" }
        return "name=$name index=${device.index} mtu=$mtu"
    }

    // Measure positive reads of the buffered application stream. The gap
    // includes app processing/scheduling. Wait measures just the read call.
    private class MtuReads(input: java.io.InputStream) : java.io.FilterInputStream(input) {
        private var received = 0L
        private var previousAt = 0L
        private var gapMs = 0L
        private var gapEnd = 0L
        private var gapWait = 0L
        private var gapOffset = 0L
        private var gapBytes = 0

        override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
            val before = android.os.SystemClock.elapsedRealtime()
            val n = super.read(buffer, offset, length)
            if (n > 0) {
                val after = android.os.SystemClock.elapsedRealtime()
                if (previousAt > 0 && after - previousAt > gapMs) {
                    gapMs = after - previousAt
                    gapEnd = after
                    gapWait = after - before
                    gapOffset = received
                    gapBytes = n
                }
                previousAt = after
                received += n
            }
            return n
        }

        fun summary(total: Long): String {
            check(total == received && gapBytes > 0)
            return "gapMs=$gapMs gapEndMs=$gapEnd gapWaitMs=$gapWait gapOffset=$gapOffset gapBytes=$gapBytes"
        }
    }

    @Test fun positiveSustainedControlledVpnTraffic() {
        val requestedDuration = InstrumentationRegistry.getArguments().getString("durationSeconds")
        assumeNotNull(requestedDuration)
        val duration = requireNotNull(requestedDuration).toInt()
        val encoded = InstrumentationRegistry.getArguments().getString("ownedVlessFixture")
        val fixture = encoded?.let(::LocalVlessFixture)
        require(duration in 10..600 || (duration == 2700 && fixture != null))
        if (fixture != null) {
            awaitVlessHost()
        }
        val scanMode = InstrumentationRegistry.getArguments().getString("wifiScanControl")
        if (scanMode != null) {
            require(scanMode in setOf("direct", "vpn") && fixture?.transport == "vless-raw-reality-vision")
            require(duration == 60 && manager.getNetworkCapabilities(manager.activeNetwork)
                ?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true)
        }
        val mtuTrial = InstrumentationRegistry.getArguments().getString("mtuTrial")
        val scope = when (mtuTrial) {
            "01-all-1500", "02-all-1500", "04-all-1500" -> "all"
            "03-fixture-1500", "05-fixture-1500" -> "fixture"
            else -> null
        }
        val scopeReceipt = scope?.let {
            require(android.os.Build.VERSION.SDK_INT == 35 && fixture?.transport == "vless-xhttp-h2-tls")
            check(context.packageName == "com.github.tfox.flutter_vless.test")
            java.io.File(context.noBackupFilesDir, "xhttp-scope").apply {
                check(createNewFile())
                writeText(it)
            }
        }
        if (mtuTrial != null) {
            require(fixture != null && scanMode == null && duration == 180)
            require(scope != null || mtuTrial in setOf("01-1500", "02-4000", "03-4000", "04-1500"))
            check(manager.getNetworkCapabilities(manager.activeNetwork)
                ?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true)
        }
        val direct = scanMode == "direct"
        val port = if (direct) requireNotNull(fixture).directOriginPort() else 18083
        if (!direct) {
            start(fixture?.config() ?: profile())
            await("initial ready") { snapshot().lineSequence().any { it == "CONNECTED" } && captured() }
        }
        val initialMtu = mtuTrial?.let(::observedMtu)
        // Only the disposable scope APK writes this after builder.establish().
        val establishedScope = scopeReceipt?.readText()
        if (scope != null) {
            val allowed = if (scope == "fixture") context.packageName else "none"
            check(establishedScope == "allowed=$allowed uid=${android.os.Process.myUid()}")
        }
        val initialGeneration = snapshot().lineSequence().count { it == "CONNECTED" }
        val initialFailures = snapshot().lineSequence().count(::isProbeFailure)
        val requestedMss = InstrumentationRegistry.getArguments().getString("fixtureTcpMaxSeg")?.toInt()
        if (requestedMss != null) {
            require(android.os.Build.VERSION.SDK_INT >= 29 && fixture?.transport == "vless-raw-reality-vision")
            require(duration <= 120 && requestedMss in setOf(0, 1024))
        }
        val digest = requestedMss?.let { MessageDigest.getInstance("SHA-256") }
        val payload = ByteArray(1024 * 1024) { (it * 17 + it / 257).toByte() }
        val total = 5L * duration * payload.size
        val now = android.os.SystemClock.elapsedRealtime()
        android.util.Log.i("FlutterVlessRecoveryTest", "SustainedStart seconds=$duration startAt=$now transport=${fixture?.transport ?: "socks"}")
        Socket().use { raw ->
            raw.soTimeout = 5000
            if (requestedMss != null) {
                raw.bind(InetSocketAddress(0))
                if (requestedMss != 0) {
                    ParcelFileDescriptor.fromSocket(raw).use { descriptor ->
                        Os.setsockoptInt(descriptor.fileDescriptor, OsConstants.IPPROTO_TCP, LINUX_TCP_MAXSEG, requestedMss)
                    }
                }
            }
            raw.connect(InetSocketAddress("10.0.2.2", port), 1500)
            (fixture?.secure(raw) ?: raw).use { socket ->
                val scanHeader = if (scanMode != null) "X-Fixture-Wifi-Scan: 1\r\n" else ""
                socket.outputStream.write(
                    "GET /bulkstream/$duration HTTP/1.1\r\nHost: 10.0.2.2:18083\r\n${scanHeader}Connection: close\r\n\r\n".toByteArray())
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
                if (fixture != null) {
                    check(header.lineSequence().any { it == "X-Fixture-Token: ${fixture.token}" }) {
                        "Unexpected tunneled origin"
                    }
                }
                val response = ByteArray(payload.size)
                val reads = if (mtuTrial != null) MtuReads(incoming) else null
                val body = DataInputStream(reads ?: incoming)
                // Keep the original stream open long enough to observe recovery.
                // A block that takes five seconds still fails the scan control.
                if (scanMode != null) socket.soTimeout = 20000
                var longestBlockMs = 0L
                // Peer pacing starts when it sends the HTTP header. Keep handshake
                // and EOF latency separate from the verified payload interval.
                val bodyAt = if (mtuTrial != null) android.os.SystemClock.elapsedRealtime() else 0L
                var verifiedAt = 0L
                var peakBlock = 0
                var peakStart = 0L
                repeat(5 * duration) { index ->
                    val blockStarted = if (scanMode != null || mtuTrial != null)
                        android.os.SystemClock.elapsedRealtime() else 0L
                    try {
                        body.readFully(response)
                    } catch (error: IOException) {
                        if (fixture != null) {
                            val failedAt = android.os.SystemClock.elapsedRealtime()
                            val failedAtEpoch = System.currentTimeMillis()
                            val events = runCatching { snapshot() }.getOrNull()
                            val failure = "SustainedReadFailure completeBytes=${index.toLong() * payload.size}" +
                                " startedAtMs=$now failedAtMs=$failedAt failedAtEpochMs=$failedAtEpoch" +
                                " receivedError=${error.javaClass.simpleName}" +
                                " captured=${runCatching { captured() }.getOrNull()}" +
                                " connectedEvents=${events?.lineSequence()?.count { it == "CONNECTED" }}" +
                                " probeFailures=${events?.lineSequence()?.count(::isProbeFailure)}"
                            android.util.Log.e("FlutterVlessRecoveryTest", failure)
                            InstrumentationRegistry.getInstrumentation().sendStatus(0, Bundle().apply {
                                putString("ownedVlessReadFailure", failure)
                            })
                            val fresh = fixture.checkFreshStream(port)
                            val after = runCatching { snapshot() }.getOrNull()
                            val freshResult = "SustainedFreshStream result=$fresh" +
                                " finishedAtMs=${android.os.SystemClock.elapsedRealtime()}" +
                                " captured=${runCatching { captured() }.getOrNull()}" +
                                " connectedEvents=${after?.lineSequence()?.count { it == "CONNECTED" }}"
                            android.util.Log.i("FlutterVlessRecoveryTest", freshResult)
                            InstrumentationRegistry.getInstrumentation().sendStatus(0, Bundle().apply {
                                putString("ownedVlessFreshStream", freshResult)
                            })
                        }
                        throw error
                    }
                    digest?.update(response)
                    val verifiedBytes = (index + 1).toLong() * payload.size
                    assertTrue("Payload mismatch at receipt of $verifiedBytes bytes", response.contentEquals(payload))
                    if (scanMode != null || mtuTrial != null) {
                        verifiedAt = android.os.SystemClock.elapsedRealtime()
                        val blockMs = verifiedAt - blockStarted
                        if (blockMs > longestBlockMs) {
                            peakBlock = index + 1
                            peakStart = blockStarted
                            longestBlockMs = blockMs
                        }
                        if (scanMode != null && blockMs >= 1000) android.util.Log.i("FlutterVlessRecoveryTest",
                            "WifiScanSlowBlock mode=$scanMode blockMs=$blockMs verifiedBytes=$verifiedBytes")
                    }
                    assertEquals("Unexpected VPN state at receipt of $verifiedBytes bytes", !direct, captured())
                    if (scanMode != null && (index == 99 || index == 199)) {
                        val shell = InstrumentationRegistry.getInstrumentation().uiAutomation
                        val started = android.os.SystemClock.elapsedRealtime()
                        val output = ParcelFileDescriptor.AutoCloseInputStream(shell.executeShellCommand("cmd wifi start-scan"))
                            .bufferedReader().use { it.readText() }
                        android.util.Log.i("FlutterVlessRecoveryTest",
                            "WifiScanRequested mode=$scanMode verifiedBytes=$verifiedBytes startedAtMs=$started " +
                                "finishedAtMs=${android.os.SystemClock.elapsedRealtime()} responseLength=${output.length}")
                    }
                    if ((index + 1) % 50 == 0) android.util.Log.i("FlutterVlessRecoveryTest",
                        "SustainedProgress verifiedBytes=$verifiedBytes")
                }
                if (scanMode != null) socket.soTimeout = 5000
                val eofStart = if (mtuTrial != null) android.os.SystemClock.elapsedRealtime() else 0L
                check(incoming.read() == -1) { "Excess fixture data" }
                if (mtuTrial != null) {
                    val eofAt = android.os.SystemClock.elapsedRealtime()
                    check(initialMtu == observedMtu(mtuTrial)) { "VPN interface changed during MTU trial" }
                    if (scopeReceipt != null) {
                        check(scopeReceipt.readText() == establishedScope)
                        android.util.Log.i("FlutterVlessRecoveryTest",
                            "MtuScope id=$mtuTrial $establishedScope startedAtMs=$now")
                    }
                    android.util.Log.i("FlutterVlessRecoveryTest",
                        "MtuTransfer id=$mtuTrial startedAtMs=$now bodyAtMs=$bodyAt verifiedAtMs=$verifiedAt " +
                            "eofStartMs=$eofStart eofAtMs=$eofAt bytes=$total peakMiB=$peakBlock " +
                            "peakStartMs=$peakStart ${requireNotNull(reads).summary(total)}")
                    android.util.Log.i("FlutterVlessRecoveryTest",
                        "MtuTrial id=$mtuTrial $initialMtu longestBlockMs=$longestBlockMs startedAtMs=$now")
                }
                if (scanMode != null) {
                    val receipt = "WifiScanEof mode=$scanMode verifiedBytes=$total longestBlockMs=$longestBlockMs" +
                        " elapsedMs=${android.os.SystemClock.elapsedRealtime() - now}"
                    android.util.Log.i("FlutterVlessRecoveryTest", receipt)
                    assertTrue("Original TLS stream crossed the five-second progress deadline ($receipt)",
                        longestBlockMs < 5000)
                }
            }
        }
        val elapsed = android.os.SystemClock.elapsedRealtime() - now
        if (direct) {
            assertFalse(captured())
            android.util.Log.i("FlutterVlessRecoveryTest", "DirectWifiScanDone bytes=$total elapsedMs=$elapsed")
            return
        }
        if (digest != null) {
            val hash = digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
            android.util.Log.i("FlutterVlessRecoveryTest", "VisionMssDigest mss=$requestedMss bytes=$total sha256=$hash")
        }
        val events = snapshot()
        val completed = events.lineSequence().count { it == "CONNECTED" }
        android.util.Log.i("FlutterVlessRecoveryTest",
            "SustainedDone elapsedMs=$elapsed sessions=1 bytes=$total readyGenerations=$initialGeneration/$completed")
        assertEquals("Unexpected worker recovery during known-good traffic", initialGeneration, completed)
        assertEquals("Periodic readiness failure during known-good traffic",
            initialFailures, events.lineSequence().count(::isProbeFailure))
        assertTrue(captured())
        if (fixture != null) android.util.Log.i("FlutterVlessRecoveryTest",
            "OwnedVlessDone transport=${fixture.transport} seconds=$duration bytes=$total elapsedMs=$elapsed startedAtMs=$now")
    }

    private fun isProbeFailure(event: String): Boolean =
        event.startsWith("AUTH_PROBE_FAILED") || event.startsWith("PATH_PROBE_FAILED")


    @Test fun validatedWifiBeforeChurn() {
        val request = android.net.NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build()
        val callback = object : ConnectivityManager.NetworkCallback() {}
        manager.requestNetwork(request, callback)
        try {
            var reevaluated = false
            val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(65)
            while (System.nanoTime() < until) {
                val active = manager.activeNetwork
                val caps = manager.getNetworkCapabilities(active)
                if (caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true) {
                    if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)) return
                    if (!reevaluated && active != null) {
                        // Ask Android NetworkMonitor to run its normal probes once.
                        manager.reportNetworkConnectivity(active, false)
                        reevaluated = true
                    }
                }
                Thread.sleep(500)
            }
            val caps = manager.getNetworkCapabilities(manager.activeNetwork)
            fail("AndroidWifi validation timed out. Active Wi-Fi=" +
                (caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true) +
                ", Internet=" + (caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true) +
                ", OS validation requested=" + reevaluated)
        } finally {
            manager.unregisterNetworkCallback(callback)
        }
    }

    @Test fun shortOwnedTcpConnectionsAndIdle() {
        val encoded = InstrumentationRegistry.getArguments().getString("ownedVlessFixture")
        assumeNotNull(encoded)
        val firstAt = InstrumentationRegistry.getArguments().getString("churnFirstAtMs")
        require(firstAt == null || firstAt == "322000")
        val fixture = LocalVlessFixture(requireNotNull(encoded))
        val workload = OwnedTcpChurn(fixture::secure, fixture.token)
        val reports = JSONArray()
        val memory = mutableListOf<JSONObject>()
        val descriptors = mutableListOf<JSONObject>()
        val resultFile = java.io.File(context.filesDir, "tcp-churn.json")
        val report = JSONObject().put("transport", fixture.transport).put("waves", reports)
        fun save() {
            report.put("xray_stats", JSONArray(memory)).put("tun_fds", JSONArray(descriptors))
            resultFile.writeText(report.toString())
        }
        val optIn = java.io.File(context.noBackupFilesDir, "tun-gc-trace-opt-in")
        assertFalse(captured())
        assertTrue(directProbe().contains("flutter-vless-direct-bypass"))
        await("Validated emulator Wi-Fi underlay before TCP churn") {
            val cap = manager.getNetworkCapabilities(manager.activeNetwork)
            cap?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true &&
                cap.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
        }
        report.put("underlay", "validated_emulator_wifi")
        reports.put(workload.series(0, fixture.directOriginPort()))
        save()
        assertFalse(captured())
        optIn.writeText("test")
        val sampler = java.util.concurrent.Executors.newSingleThreadExecutor()
        val collecting = AtomicBoolean(true)
        try {
            start(fixture.config())
            await("VPN ready for short TCP connections") { captured() && snapshot().lineSequence().any { it == "CONNECTED" } }
            val originalReady = snapshot().lineSequence().count { it == "CONNECTED" }
            val tun = ownedWorker("libtun2socks.so", null)
            val xray = ownedWorker("libxray.so", "run")
            val port = NativeOwnedStatsReader.endpoint(context)
            val baseline = android.os.SystemClock.elapsedRealtime()
            report.put("baseline_ms", baseline)
            val samples = sampler.submit {
                var nextMemory = baseline
                while (collecting.get()) {
                    val now = android.os.SystemClock.elapsedRealtime()
                    val due = now + 1000
                    workload.samplePending(now)
                    // Count only this TUN worker's socket FDs. Its other sockets and readiness
                    // probes are included; this is not a count of internal gVisor endpoints.
                    val fds = java.io.File("/proc/${tun.pid}/fd").listFiles()
                    var sockets = 0
                    var denied = 0
                    var gone = 0
                    for (fd in fds.orEmpty()) {
                        try {
                            if (Os.readlink(fd.path).startsWith("socket:[")) sockets++
                        } catch (e: android.system.ErrnoException) {
                            if (e.errno == OsConstants.ENOENT) gone++ else denied++
                        }
                    }
                    val fdRow = JSONObject().put("at_ms", now).put("raced_fds", gone).put("unreadable_fds", denied)
                    fdRow.put("socket_fds", if (fds != null && denied == 0) sockets else JSONObject.NULL)
                    descriptors.add(fdRow)
                    if (now >= nextMemory) {
                        memory.add(NativeOwnedStatsReader.memory(context, port))
                        nextMemory = now + 5000
                    }
                    val remaining = due - android.os.SystemClock.elapsedRealtime()
                    if (remaining > 0 && collecting.get()) android.os.SystemClock.sleep(remaining)
                }
            }
            android.os.SystemClock.sleep(15000)
            // Optional control on one hosted AVD. Keep the normal warm-up,
            // sampler and every inter-wave delay. Never move a late start back.
            if (firstAt != null) {
                val target = firstAt.toLong()
                val earliest = android.os.SystemClock.elapsedRealtime()
                val extra = (target - earliest).coerceAtLeast(0L)
                if (extra > 0) android.os.SystemClock.sleep(extra)
                report.put("first_wave_alignment", JSONObject().put("target_ms", target)
                    .put("earliest_ms", earliest).put("extra_wait_ms", extra))
            }
            for (wave in 1..3) {
                val row = workload.series(wave, 18083)
                android.os.SystemClock.sleep(62000)
                row.put("idle_end_ms", android.os.SystemClock.elapsedRealtime())
                reports.put(row)
                if (wave == 1 && firstAt != null) {
                    val rows = row.getJSONArray("connections")
                    val inside = (0 until rows.length()).count {
                        rows.getJSONObject(it).getLong("start_ms") in 320000L until 350000L
                    }
                    report.getJSONObject("first_wave_alignment")
                        .put("actual_start_ms", row.getLong("start_ms")).put("starts_in_window", inside)
                }
                assertTrue("VPN lost after series $wave", captured())
                assertEquals(originalReady, snapshot().lineSequence().count { it == "CONNECTED" })
                assertEquals(tun, ownedWorker("libtun2socks.so", null))
                assertEquals(xray, ownedWorker("libxray.so", "run"))
            }
            collecting.set(false)
            samples.get(10, TimeUnit.SECONDS)
            save()
        } finally {
            collecting.set(false)
            sampler.shutdownNow()
            if (sampler.awaitTermination(6, TimeUnit.SECONDS)) save()
            optIn.delete()
        }
    }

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
