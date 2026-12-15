package com.github.tfox.flutter_vless.xray.service

import org.junit.Assert.*
import org.junit.Test
import java.net.ConnectException
import java.net.SocketTimeoutException

/** Deterministic clock and no sockets. Also runnable with ordinary JVM JUnit. */
class OwnedHostReadinessTest {
    private val ready = HostPath(true, false, true, true, false, false)
    private val marker = "HTTP/1.1 200 OK\r\n\r\nflutter-vless-direct-bypass"
    private val retry = ConnectException()
    private var clock = 0L
    private var attempts = 0
    private val events = mutableListOf<String>()

    private fun run(path: () -> HostPath, reply: () -> String) =
        awaitOwnedHost(path, { attempts++; reply() }, { if (it === retry) "ENETUNREACH" else null },
            { events.add(it) }, { clock }, { clock += it })

    @Test fun noProbeUntilRoutedThenRetryOnlyTransientFailure() {
        run({ ready.copy(ipv4 = clock >= 500) }) {
            if (attempts == 1) throw retry
            marker
        }
        assertEquals(750L, clock)
        assertEquals(2, attempts)
        assertTrue(events.any { it.contains("ENETUNREACH") })
        assertTrue(events.last().contains("verified"))
    }

    @Test fun missingRouteAndPersistentUnreachabilityFailClosed() {
        assertTrue(runCatching { run({ ready.copy(active = false) }) { marker } }.isFailure)
        assertEquals(30_000L, clock)
        assertEquals(0, attempts)
        assertTrue(runCatching { run({ ready }) { throw retry } }.isFailure)
        assertEquals(60_000L, clock)
        assertEquals(120, attempts)
    }

    @Test fun lostPathAndLateReplyCannotPass() {
        assertTrue(runCatching { run({ ready.copy(ipv4 = attempts == 0) }) { marker } }.isFailure)
        assertTrue(runCatching { run({ ready }) { clock += 30_000L; marker } }.isFailure)
        assertEquals(2, attempts)
    }

    @Test fun wrongBodyTimeoutAndUnexpectedVpnNeverRetry() {
        assertTrue(runCatching { run({ ready }) { marker + "-wrong" } }.isFailure)
        assertTrue(runCatching { run({ ready }) { throw SocketTimeoutException() } }.exceptionOrNull() is SocketTimeoutException)
        assertTrue(runCatching { run({ ready.copy(vpn = true) }) { marker } }.isFailure)
        assertEquals(2, attempts)
        assertEquals(0L, clock)
    }
}
