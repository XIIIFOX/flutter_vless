package com.github.tfox.flutter_vless.xray.service

import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.system.Os
import org.json.JSONArray
import org.json.JSONObject
import java.io.DataInputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLSocket

/** Open on an absolute schedule; payload completion never paces subsequent sockets. */
internal class OwnedTcpChurn(private val secure: (Socket) -> SSLSocket, private val token: String) {
    private val up = 5120
    private val down = 8192
    private class Pending(val socket: Socket, val startedMs: Long) {
        @Volatile var sample: Pair<Long, InetSocketAddress>? = null
        @Volatile var error: String? = null
    }
    private val connecting = ConcurrentHashMap<Int, Pending>()

    // Socket.localPort remains -1 until connect returns. Sample only pending
    // connects from the existing device sampler. Never pre-bind the socket,
    // alter its options or consume SO_ERROR (which clears the pending error).
    fun samplePending(now: Long) {
        if (Build.VERSION.SDK_INT < 29) return // fromSocket must duplicate the descriptor
        for (pending in connecting.values) {
            if (now - pending.startedMs !in 250L..6500L || pending.sample != null) continue
            try {
                val local = ParcelFileDescriptor.fromSocket(pending.socket).use {
                    Os.getsockname(it.fileDescriptor) as InetSocketAddress
                }
                if (local.port > 0) pending.sample = SystemClock.elapsedRealtime() to local
                else pending.error = "unassigned"
            } catch (e: Exception) {
                // A connect can finish between reading the map and duplicating
                // the descriptor. This observation must not affect its result.
                pending.error = e.javaClass.simpleName
            }
        }
    }

    private fun recordLocal(row: JSONObject, endpoint: InetSocketAddress) {
        row.put("local_port", endpoint.port)
        row.put("source_is_tun", endpoint.address.hostAddress == "26.26.26.1")
    }

    private fun body(id: Int, size: Int) = ByteArray(size) { i ->
        if (i < 4) (id ushr (8 * (3 - i))).toByte() else (id * 31 + i * 17 + i / 257).toByte()
    }

    private fun exchange(id: Int, port: Int, expectedStartMs: Long): JSONObject {
        val started = SystemClock.elapsedRealtime()
        val row = JSONObject().put("id", id).put("start_ms", started).put("start_lateness_ms", started - expectedStartMs)
        var stage = "connect"
        try {
            Socket().use { raw ->
                val pending = Pending(raw, started)
                connecting[id] = pending
                try {
                    raw.connect(InetSocketAddress("10.0.2.2", port), 8000)
                    row.put("connected_ms", SystemClock.elapsedRealtime() - started)
                } catch (e: Exception) {
                    val observed = pending.sample
                    if (observed != null) {
                        recordLocal(row, observed.second)
                        row.put("pending_sample_ms", observed.first - started)
                    } else {
                        row.put("pending_sample_error", pending.error ?: "not_observed")
                    }
                    throw e
                } finally {
                    connecting.remove(id)
                }
                try {
                    recordLocal(row, raw.localSocketAddress as InetSocketAddress)
                } catch (e: Exception) {
                    row.put("local_sample_error", e.javaClass.simpleName)
                }
                stage = "tls"
                secure(raw).use { tls ->
                    tls.soTimeout = 8000
                    tls.startHandshake()
                    row.put("tls_ready_ms", SystemClock.elapsedRealtime() - started)
                    stage = "write"
                    val request = "POST /tcp-churn/$id HTTP/1.1\r\nHost: 10.0.2.2:18083\r\n" +
                        "Content-Length: $up\r\nConnection: close\r\n\r\n"
                    tls.outputStream.write(request.toByteArray(Charsets.US_ASCII))
                    tls.outputStream.write(body(id, up))
                    val header = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: $down\r\n" +
                        "X-Fixture-Token: $token\r\nX-Churn-Id: $id\r\n\r\n"
                    stage = "response_header"
                    val reader = DataInputStream(tls.inputStream.buffered())
                    val received = ByteArray(header.length)
                    reader.readFully(received)
                    check(received.contentEquals(header.toByteArray(Charsets.US_ASCII))) { "Invalid receipt header" }
                    row.put("response_header_ms", SystemClock.elapsedRealtime() - started)
                    stage = "response_body"
                    val payload = ByteArray(down)
                    reader.readFully(payload)
                    check(payload.contentEquals(body(id, down))) { "Invalid response payload" }
                    row.put("verified_body_ms", SystemClock.elapsedRealtime() - started)
                    stage = "eof"
                    check(reader.read() == -1) { "Unexpected excess data" }
                    row.put("eof_ms", SystemClock.elapsedRealtime() - started)
                }
            }
        } catch (e: Exception) {
            row.put("error_stage", stage).put("error_class", e.javaClass.simpleName)
        }
        return row.put("lifetime_ms", SystemClock.elapsedRealtime() - started)
    }

    fun series(index: Int, port: Int): JSONObject {
        // One task per offered socket, hard-bounded by the series size (200). A blocked
        // earlier handshake must not delay the scheduled start of a different socket.
        val workers = Executors.newCachedThreadPool()
        try {
            val start = SystemClock.elapsedRealtime()
            val futures = (0 until 200).map { offset ->
                val due = start + offset * 100L
                val remaining = due - SystemClock.elapsedRealtime()
                if (remaining > 0) SystemClock.sleep(remaining)
                workers.submit<JSONObject> { exchange(index * 200 + offset, port, due) }
            }
            val rows = futures.map { it.get(30, TimeUnit.SECONDS) }
            val end = SystemClock.elapsedRealtime()
            val successes = rows.count { !it.has("error_stage") }
            return JSONObject().put("series", index).put("start_ms", start).put("end_ms", end)
                .put("connections", JSONArray(rows)).put("verified_upload", up * successes)
                .put("verified_download", down * successes)
        } finally {
            workers.shutdownNow()
            check(workers.awaitTermination(7, TimeUnit.SECONDS))
        }
    }
}
