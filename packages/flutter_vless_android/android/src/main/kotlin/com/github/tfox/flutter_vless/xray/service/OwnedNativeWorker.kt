package com.github.tfox.flutter_vless.xray.service

import android.os.Process as AndroidProcess
import android.system.Os
import android.system.OsConstants
import java.io.File
import java.io.InputStream
import java.util.concurrent.TimeUnit

/** Owns the exact native VPN child across a graceful stop and forced reap. */
internal class OwnedNativeWorker private constructor(
    val process: Process,
    private val identity: Identity,
) {
    private data class Identity(val pid: Int, val parent: Int, val started: Long)

    fun killIfStillOwned() {
        // Android's UNIXProcess inherits the base destroyForcibly implementation,
        // which sends the same graceful signal as destroy(). Match the launch
        // receipt before sending SIGKILL, including after any child exit.
        synchronized(process) {
            if (process.isAlive && readIdentity(identity.pid) == identity) {
                // The caller's bounded wait verifies that the process exited.
                runCatching { Os.kill(identity.pid, OsConstants.SIGKILL) }
            }
        }
    }

    companion object {
        // Both the receipt and admission token are sent by this launcher. exec
        // preserves the PID/start time and passes every argument verbatim.
        private const val LAUNCH = "printf '%s\\n' \"\$\$\" && IFS= read -r admission && [ \"\$admission\" = start ] && exec \"\$@\""

        fun start(builder: ProcessBuilder, closeInput: Boolean = false): OwnedNativeWorker {
            val arguments = builder.command().toList()
            val child = builder.command(listOf("/system/bin/sh", "-c", LAUNCH, "flutter-vless-worker") + arguments).start()
            var admitted = false
            try {
                val pid = readPidReceipt(child.inputStream)
                val identity = checkNotNull(readIdentity(pid)?.takeIf { it.parent == AndroidProcess.myPid() }) {
                    "Native VPN launch receipt did not identify this child"
                }
                child.outputStream.write("start\n".toByteArray(Charsets.US_ASCII))
                child.outputStream.flush()
                if (closeInput) child.outputStream.close()
                admitted = true
                return OwnedNativeWorker(child, identity)
            } finally {
                if (!admitted) {
                    // EOF denies admission even if the shell has not read yet.
                    runCatching { child.outputStream.close() }
                    child.destroy()
                    child.waitFor(1, TimeUnit.SECONDS)
                }
            }
        }

        private fun readPidReceipt(input: InputStream): Int {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
            val digits = StringBuilder()
            while (System.nanoTime() - deadline < 0) {
                if (input.available() == 0) {
                    Thread.sleep(5)
                    continue
                }
                val next = input.read()
                if (next == '\n'.code) {
                    return checkNotNull(digits.toString().toIntOrNull()?.takeIf { it > 0 })
                }
                check(next in '0'.code..'9'.code && digits.length < 10) { "Invalid native VPN launch receipt" }
                digits.append(next.toChar())
            }
            error("Timed out waiting for the native VPN launch receipt")
        }

        private fun readIdentity(pid: Int): Identity? = runCatching {
            val stat = File("/proc/$pid/stat").readText()
            val fields = stat.substringAfterLast(") ").trim().split(' ')
            Identity(pid, fields[1].toInt(), fields[19].toLong())
        }.getOrNull()
    }
}
