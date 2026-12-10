package com.github.tfox.flutter_vless.xray.service

import android.os.SystemClock
import org.json.JSONArray
import org.json.JSONObject
import java.io.DataInputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLSocket

/** Open on an absolute schedule; payload completion never paces subsequent sockets. */
internal class OwnedTcpChurn(private val secure: (Socket) -> SSLSocket, private val token: String) {
    private val up = 5120
    private val down = 8192
    private fun body(id: Int, size: Int) = ByteArray(size) { i ->
        if (i < 4) (id ushr (8 * (3 - i))).toByte() else (id * 31 + i * 17 + i / 257).toByte()
    }

    private fun exchange(id: Int, port: Int, expectedStartMs: Long): JSONObject {
        val started = SystemClock.elapsedRealtime()
        Socket().use { raw ->
            raw.connect(InetSocketAddress("10.0.2.2", port), 3000)
            secure(raw).use { tls ->
                val request = "POST /tcp-churn/$id HTTP/1.1\r\nHost: 10.0.2.2:18083\r\n" +
                    "Content-Length: $up\r\nConnection: close\r\n\r\n"
                tls.outputStream.write(request.toByteArray(Charsets.US_ASCII))
                tls.outputStream.write(body(id, up))
                val header = "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: $down\r\n" +
                    "X-Fixture-Token: $token\r\nX-Churn-Id: $id\r\n\r\n"
                val reader = DataInputStream(tls.inputStream.buffered())
                val received = ByteArray(header.length)
                reader.readFully(received)
                check(received.contentEquals(header.toByteArray(Charsets.US_ASCII))) { "Invalid header for stream $id" }
                val payload = ByteArray(down)
                reader.readFully(payload)
                check(payload.contentEquals(body(id, down)) && reader.read() == -1) { "Invalid payload or EOF on stream $id" }
            }
        }
        return JSONObject().put("id", id).put("start_ms", started).put("start_lateness_ms", started - expectedStartMs)
            .put("lifetime_ms", SystemClock.elapsedRealtime() - started)
    }

    fun series(index: Int, port: Int): JSONObject {
        val workers = Executors.newFixedThreadPool(16)
        try {
            val start = SystemClock.elapsedRealtime()
            val futures = (0 until 200).map { offset ->
                val due = start + offset * 100L
                val remaining = due - SystemClock.elapsedRealtime()
                if (remaining > 0) SystemClock.sleep(remaining)
                workers.submit<JSONObject> { exchange(index * 200 + offset, port, due) }
            }
            val rows = futures.map { it.get(8, TimeUnit.SECONDS) }
            val end = SystemClock.elapsedRealtime()
            val lags = rows.map { it.getLong("start_lateness_ms") }.sorted()
            check(lags[189] <= 250 && lags.last() <= 1000) { "Missed 10/s launch cadence: p95=${lags[189]}, max=${lags.last()} ms" }
            return JSONObject().put("series", index).put("start_ms", start).put("end_ms", end)
                .put("connections", JSONArray(rows)).put("verified_upload", up * rows.size)
                .put("verified_download", down * rows.size)
        } finally {
            workers.shutdownNow()
            check(workers.awaitTermination(7, TimeUnit.SECONDS))
        }
    }
}
