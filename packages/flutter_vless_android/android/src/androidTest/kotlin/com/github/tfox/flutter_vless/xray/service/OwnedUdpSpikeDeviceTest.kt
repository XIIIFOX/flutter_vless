package com.github.tfox.flutter_vless.xray.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.github.tfox.flutter_vless.xray.dto.XrayConfig
import com.github.tfox.flutter_vless.xray.utils.AppConfigs
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.DataInputStream
import java.io.File
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.locks.LockSupport
import kotlin.concurrent.thread

/** One request, then a paced UDP downlink from a SOCKS5 fixture in the test
 * process. The production VPN daemon and its child processes run separately. */
@RunWith(AndroidJUnit4::class)
class OwnedUdpSpikeDeviceTest {
    private companion object {
        const val PORT = 18082
        const val SIZE = 1280
        const val RATE = 4096
        const val BURST = 8
        const val RECOVERY_GROUPS = 32 // Same rolling catch-up limit as FV_VIDEO_RECOVERY.
        const val PLANNED = RATE * 60
        const val SECOND = 1_000_000_000L
        const val HEADER = 22 // SOCKS RSV, FRAG, ATYP, IPv6, port
    }

    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val manager = context.getSystemService(ConnectivityManager::class.java)
    private val target = InetAddress.getByName("2001:db8:41::42")
    private val local = InetAddress.getByAddress(byteArrayOf(127, 0, 0, 1))
    private var started = false
    private fun captured() = manager.getNetworkCapabilities(manager.activeNetwork)
        ?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true

    private fun start(port: Int) {
        check(!captured() && !XrayVPNService.hasAcceptedSession() && VpnService.prepare(context) == null)
        val profile = JSONObject("""{
            "inbounds":[],
            "dns":{"servers":["tcp://127.0.0.1:9"]},
            "outbounds":[
                {"tag":"blocked","protocol":"blackhole"},
                {"tag":"owned","protocol":"socks","settings":{"address":"127.0.0.1","port":$port}}
            ],
            "routing":{"domainStrategy":"AsIs","rules":[
                {"type":"field","network":"udp","ip":["2001:db8:41::42/128"],"port":"$PORT","outboundTag":"owned"},
                {"type":"field","network":"tcp,udp","outboundTag":"blocked"}
            ]}
        }""")
        val connecting = AtomicBoolean()
        val ready = CountDownLatch(1)
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                @Suppress("DEPRECATION")
                val state = intent?.getSerializableExtra("STATE") as? AppConfigs.V2RAY_STATES ?: return
                if (state == AppConfigs.V2RAY_STATES.V2RAY_CONNECTING) connecting.set(true)
                if (state == AppConfigs.V2RAY_STATES.V2RAY_CONNECTED && connecting.get()) ready.countDown()
            }
        }
        context.registerReceiver(receiver, IntentFilter(AppConfigs.V2RAY_CONNECTION_INFO), Context.RECEIVER_NOT_EXPORTED)
        try {
            started = true
            context.startForegroundService(Intent(context, XrayVPNService::class.java)
                .putExtra("COMMAND", AppConfigs.V2RAY_SERVICE_COMMANDS.START_SERVICE)
                .putExtra("PROXY_ONLY", false)
                .putExtra("V2RAY_CONFIG", XrayConfig(V2RAY_FULL_JSON_CONFIG = profile.toString(),
                    ANDROID_DNS_POLICY = "config", LOCAL_SOCKS5_PORT = 10807, REMARK = "Owned UDP downlink",
                    PLUGIN_OPTIONS_JSON = """{"reconnect":{"enabled":false}}""")))
            check(ready.await(30, TimeUnit.SECONDS) && captured()) { "VPN not ready" }
            val link = requireNotNull(manager.getLinkProperties(manager.activeNetwork))
            check(link.linkAddresses.any { it.address.address.size == 16 })
            check(link.routes.any { it.destination.address.address.size == 16 && it.destination.prefixLength == 0 })
        } finally { context.unregisterReceiver(receiver) }
    }

    @After fun stop() {
        if (!started) return
        context.startService(Intent(context, XrayVPNService::class.java)
            .putExtra("COMMAND", AppConfigs.V2RAY_SERVICE_COMMANDS.STOP_SERVICE))
        val deadline = System.nanoTime() + 5 * SECOND
        while ((captured() || XrayVPNService.hasAcceptedSession()) && System.nanoTime() < deadline) Thread.sleep(50)
        check(!captured() && !XrayVPNService.hasAcceptedSession()) { "VPN session survived STOP" }
        started = false
    }

    @Test fun pacedUdpDownlink() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("ownedUdpSpike") == "true")
        check(Build.VERSION.SDK_INT == 35 && Build.HARDWARE in setOf("ranchu", "goldfish"))
        // Bind before capture. The single trigger drives the SOCKS handshake
        // synchronously, with no background TCP acceptor to leave running.
        ServerSocket(0, 1, local).use { server ->
            DatagramSocket(0, local).use { relay ->
                server.soTimeout = 8000
                relay.soTimeout = 8000
                start(server.localPort)
                try {
                    DatagramSocket().use { client ->
                        client.receiveBufferSize = 1024 * 1024
                        client.soTimeout = 100
                        val trigger = ByteArray(32).also { SecureRandom().nextBytes(it) }
                        client.send(DatagramPacket(trigger, trigger.size, target, PORT))
                        server.accept().use { control ->
                            associate(control, relay.localPort)
                            val request = DatagramPacket(ByteArray(HEADER + trigger.size + 1), HEADER + trigger.size + 1)
                            relay.receive(request)
                            val header = byteArrayOf(0, 0, 0, 4) + target.address +
                                byteArrayOf((PORT shr 8).toByte(), PORT.toByte())
                            check(request.address == local && request.length == HEADER + trigger.size &&
                                request.data.copyOf(request.length).contentEquals(header + trigger))
                            val mtu = InstrumentationRegistry.getArguments().getString("ownedUdpMtu")
                            if (mtu == null) {
                                stream(relay, client, header, request.port)
                            } else {
                                check(mtu == "1500" || mtu == "4000")
                                verifyMtuAndStream(relay, client, header, request.port, mtu.toInt())
                            }
                            check(captured())
                        }
                    }
                } finally { stop() }
            }
        }
    }

    private fun linkIdentity(): JSONObject {
        val link = requireNotNull(manager.getLinkProperties(manager.activeNetwork))
        val name = requireNotNull(link.interfaceName)
        check(captured() && name.matches(Regex("tun[0-9]+")))
        val iface = requireNotNull(NetworkInterface.getByName(name))
        check(iface.index > 0)
        return JSONObject().put("name", name).put("index", iface.index).put("mtu", iface.getMTU())
    }

    // Only the active TUN row is used. Sample outside the paced transfer via
    // the instrumentation shell, just like the independent host CPU sampler.
    private fun counters(name: String): List<Long> {
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        val descriptor = automation.executeShellCommand("cat /proc/net/dev")
        return ParcelFileDescriptor.AutoCloseInputStream(descriptor).bufferedReader().useLines { lines ->
            val row = lines.single { it.substringBefore(':').trim() == name }
            val stats = row.substringAfter(':').trim().split(Regex("\\s+")).map(String::toLong)
            check(stats.size == 16)
            // rx and tx, each as bytes, packets, errors, dropped.
            stats.take(4) + stats.subList(8, 12)
        }
    }

    private fun verifyMtuAndStream(relay: DatagramSocket, client: DatagramSocket, header: ByteArray, port: Int, mtu: Int) {
        val initial = linkIdentity()
        check(initial.getInt("mtu") == mtu) { "Wrong initial TUN MTU" }
        val name = initial.getString("name")
        val batches = JSONArray()
        val proof = JSONObject().put("before", initial).put("batches", batches)
        val file = File(context.filesDir, "udp-spike.json")
        val random = SecureRandom()
        val trials = runCatching {
            client.soTimeout = 2000
            relay.soTimeout = 2000
            for (size in listOf(SIZE, mtu - 48)) {
                val batch = JSONObject().put("size", size).put("requests", 0).put("replies", 0)
                batches.put(batch)
                // Let API 35 finish its initial connectivity probes. Only the
                // idle wait is retried, never a test datagram or failed batch.
                val deadline = now() + 2 * SECOND
                var before = counters(name)
                while (now() < deadline) {
                    Thread.sleep(150)
                    val current = counters(name)
                    if (current == before) break
                    before = current
                }
                batch.put("start", JSONArray(before))
                repeat(8) { id ->
                    val payload = ByteArray(size).also(random::nextBytes)
                    ByteBuffer.wrap(payload).putInt(id)
                    client.send(DatagramPacket(payload, size, target, PORT))
                    val request = DatagramPacket(ByteArray(HEADER + size + 1), HEADER + size + 1)
                    relay.receive(request)
                    check(request.address == local && request.port == port && request.length == HEADER + size &&
                        request.data.copyOf(request.length).contentEquals(header + payload)) { "changed uplink size=$size id=$id" }
                    batch.put("requests", id + 1)
                    val answer = ByteArray(size).also(random::nextBytes)
                    ByteBuffer.wrap(answer).putInt(id.inv())
                    relay.send(DatagramPacket(header + answer, HEADER + size, local, port))
                    val returned = DatagramPacket(ByteArray(size + 1), size + 1)
                    client.receive(returned)
                    check(returned.address == target && returned.port == PORT && returned.length == size &&
                        returned.data.copyOf(size).contentEquals(answer)) { "changed downlink size=$size id=$id" }
                    batch.put("replies", id + 1)
                }
                batch.put("end", JSONArray(counters(name)))
            }
        }
        client.soTimeout = 100
        relay.soTimeout = 8000
        // Preserve the boundary evidence even if the transfer fails, and
        // still run the original speed test if a boundary datagram failed.
        val delivery = runCatching { stream(relay, client, header, port, recordRanges = true) }
        // stream writes the receipt before checking for loss. Read the live TUN
        // even on failure, before stop(), without hiding the original error.
        val identity = runCatching {
            val lastLink = linkIdentity()
            proof.put("after", lastLink)
            check(initial.getString("name") == lastLink.getString("name") &&
                initial.getInt("index") == lastLink.getInt("index") && lastLink.getInt("mtu") == mtu) {
                "TUN changed during UDP transfer"
            }
        }
        val receipt = if (file.isFile) JSONObject(file.readText()) else JSONObject()
        proof.put("delivery_check_failed", delivery.isFailure)
        file.writeText(receipt.put("mtu_probe", proof).toString())
        delivery.getOrThrow()
        identity.getOrThrow()
        trials.getOrThrow()
    }

    private fun associate(control: Socket, relayPort: Int) {
        check(control.inetAddress == local)
        control.soTimeout = 5000
        val input = DataInputStream(control.getInputStream())
        val output = control.getOutputStream()
        check(input.readUnsignedByte() == 5)
        val count = input.readUnsignedByte()
        check(count in 1..16 && 0.toByte() in ByteArray(count).also(input::readFully))
        output.write(byteArrayOf(5, 0))
        check(input.readUnsignedByte() == 5 && input.readUnsignedByte() == 3 && input.readUnsignedByte() == 0)
        val size = when (input.readUnsignedByte()) {
            1 -> 4
            4 -> 16
            3 -> input.readUnsignedByte().also { check(it in 1..253) }
            else -> error("Invalid UDP association")
        }
        input.readFully(ByteArray(size + 2))
        output.write(byteArrayOf(5, 0, 0, 1, 127, 0, 0, 1, (relayPort shr 8).toByte(), relayPort.toByte()))
    }

    // The full expected payload matches the macOS probe. Reuse 256 templates
    // because only the sequence prefix varies beyond the low byte.
    private fun body(id: Int) = ByteArray(SIZE) { (id + 31 * it).toByte() }
    private fun now() = SystemClock.elapsedRealtimeNanos()

    private fun stream(relay: DatagramSocket, client: DatagramSocket, header: ByteArray, port: Int,
                       recordRanges: Boolean = false) {
        val frames = Array(256) { ByteBuffer.wrap(header + body(it)) }
        val payloads = Array(256) { ByteBuffer.wrap(body(it) + 0.toByte()) }
        val incoming = DatagramPacket(ByteArray(SIZE + 1), SIZE + 1)
        val packet = ByteBuffer.wrap(incoming.data)
        val seen = BooleanArray(PLANNED)
        val tx = IntArray(800)
        val rx = IntArray(800)
        val senderFailure = AtomicReference<Throwable?>()
        val done = CountDownLatch(1)
        val cancelled = AtomicBoolean()
        var sent = 0
        var sendEnd = 0L
        var maxLag = 0L
        val begin = now() + 50_000_000L
        val producer = thread(name = "owned-udp-origin", isDaemon = true) {
            try {
                val reply = DatagramPacket(frames[0].array(), HEADER + SIZE, local, port)
                val recent = LongArray(RECOVERY_GROUPS)
                for (base in 0 until PLANNED step BURST) {
                    val ideal = begin + base * SECOND / RATE
                    val slot = base / BURST % RECOVERY_GROUPS
                    val due = maxOf(ideal, recent[slot] + RECOVERY_GROUPS * BURST * SECOND / (2 * RATE))
                    while (!cancelled.get()) {
                        val left = due - now()
                        if (left <= 0) break
                        LockSupport.parkNanos(left)
                    }
                    val wake = now()
                    if (cancelled.get() || wake - begin >= 75 * SECOND) break
                    recent[slot] = wake
                    maxLag = maxOf(maxLag, wake - ideal)
                    for (id in base until base + BURST) {
                        reply.data = frames[id and 255].putInt(HEADER, id).array()
                        relay.send(reply)
                        sent++
                    }
                    tx[((now() - begin) / 100_000_000L).toInt().coerceAtMost(tx.lastIndex)] += BURST
                }
            } catch (e: Throwable) {
                senderFailure.set(e)
            } finally {
                sendEnd = now()
                done.countDown()
            }
        }
        var received = 0
        var bad = 0
        var duplicates = 0
        var reordered = 0
        var highest = -1
        var last = begin
        var gap = 0L
        try {
            while (now() - begin < 78 * SECOND) {
                if (done.count == 0L && now() >= sendEnd + 2 * SECOND) break
                incoming.length = incoming.data.size
                try { client.receive(incoming) } catch (_: SocketTimeoutException) { continue }
                val time = now()
                if (done.count == 0L && time >= sendEnd + 2 * SECOND) break
                val id = packet.getInt(0)
                if (incoming.length != SIZE || incoming.address != target || incoming.port != PORT ||
                    id !in seen.indices || !incoming.data.contentEquals(payloads[id and 255].putInt(0, id).array())) {
                    bad++
                    continue
                }
                if (seen[id]) { duplicates++; continue }
                seen[id] = true
                received++
                if (id < highest) reordered++ else highest = id
                gap = maxOf(gap, time - last)
                last = time
                rx[((time - begin) / 100_000_000L).toInt().coerceIn(rx.indices)]++
            }
        } finally {
            cancelled.set(true)
            if (!done.await(1, TimeUnit.SECONDS)) relay.close()
            producer.join(2000)
            check(!producer.isAlive) { "UDP origin did not stop" }
        }
        var holes = 0
        var longest = 0
        var run = 0
        for (i in 0 until sent) {
            if (seen[i]) run = 0 else {
                if (run++ == 0) holes++
                longest = maxOf(longest, run)
            }
        }
        val receipt = JSONObject().put("started_ms", begin / 1_000_000L)
            .put("elapsed_ms", (maxOf(sendEnd, last) - begin) / 1_000_000L)
            .put("sender_ms", (sendEnd - begin) / 1_000_000L)
            .put("sender_failed", senderFailure.get() != null).put("socket_rcvbuf", client.receiveBufferSize)
            .put("recovery_groups", RECOVERY_GROUPS).put("drain_limit_ms", 2000)
            .put("planned", PLANNED).put("size", SIZE).put("burst", BURST).put("rate", RATE)
            .put("sent", sent).put("unsent", PLANNED - sent).put("received", received)
            .put("lost", sent - received).put("duplicates", duplicates).put("bad", bad)
            .put("reordered", reordered).put("missing_ranges", holes).put("longest_missing", longest)
            .put("max_sender_lag_ms", maxLag / 1e6).put("max_gap_ms", gap / 1e6)
            .put("sent_by_100ms", JSONArray(tx)).put("received_by_100ms", JSONArray(rx))
        if (recordRanges) {
            // Inclusive IDs, zero-based. Scan only after both load threads have stopped.
            val ranges = JSONArray()
            var i = 0
            while (i < sent && ranges.length() < 20) {
                if (seen[i]) { i++; continue }
                val first = i
                while (i < sent && !seen[i]) i++
                ranges.put(JSONArray().put(first).put(i - 1))
            }
            receipt.put("first_missing_ranges", ranges)
        }
        File(context.filesDir, "udp-spike.json").writeText(receipt.toString())
        senderFailure.get()?.let { throw AssertionError("UDP origin failed", it) }
        check(highest < sent && sent == PLANNED && received == PLANNED && duplicates == 0 && bad == 0)
    }
}
