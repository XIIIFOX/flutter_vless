package com.github.tfox.flutter_vless.xray.service

import java.io.IOException

/** No remote Internet validation is needed for the emulator's host alias. */
internal data class HostPath(val active: Boolean, val vpn: Boolean, val ipv4: Boolean,
                             val wifi: Boolean, val cellular: Boolean, val validated: Boolean)

internal fun awaitOwnedHost(
    path: () -> HostPath,
    probe: () -> String,
    unreachable: (IOException) -> String?,
    log: (String) -> Unit,
    nowMs: () -> Long = { System.nanoTime() / 1_000_000L },
    sleep: (Long) -> Unit = { Thread.sleep(it) }
) {
    val started = nowMs()
    var previous: HostPath? = null
    var attempts = 0
    fun event(state: String) = log("OwnedHost $state elapsedMs=${nowMs() - started} attempts=$attempts")
    while (nowMs() - started < 30_000L) {
        val current = path()
        if (previous != current) event(current.toString())
        previous = current
        check(!current.vpn) { "Unexpected VPN before VLESS control" }
        if (current.active && current.ipv4) {
            attempts++
            val response = try {
                probe()
            } catch (e: IOException) {
                val reason = unreachable(e) ?: throw e
                event(reason)
                null
            }
            if (response != null) {
                check(response.startsWith("HTTP/1.1 200 OK\r\n") &&
                    response.substringAfter("\r\n\r\n", "") == "flutter-vless-direct-bypass") {
                    "Unexpected emulator host control response"
                }
                val verified = path()
                check(verified.active && verified.ipv4 && !verified.vpn && nowMs() - started < 30_000L) {
                    "Invalid or late host control, last=$verified"
                }
                event("verified")
                return
            }
        }
        sleep((30_000L - (nowMs() - started)).coerceIn(0L, 250L))
    }
    error("Emulator host not ready after 30s, attempts=$attempts, last=$previous")
}
