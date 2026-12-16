# Android TCP tuple reuse fixture

Use a fresh disposable ranchu emulator only. This debuggable APK is separate from
the plugin and Example. Its launch activity requires the caller to hold
`android.permission.DUMP`. The VPN service is private, requires prior VPN
approval, and routes only this package to `198.18.0.10/32`. The authenticated
loopback peer handles only TCP CONNECT to port 18083 and never dials a destination.

From the repository root, set `ANDROID_HOME` and use JDK 21, Android API 35,
Build Tools 35.0.0, NDK 28.2.13676358, Go 1.26.3 and Python 3.9+. The builder
downloads pinned source modules, verifies the edits and creates a single-use
APK with a temporary local test identity. It makes no device changes.
The default control comes from the verified Maven Central protect1 AAR in
the Gradle cache after a normal Example build. For an empty cache, pass
the protect2 Maven directory below. Both AARs have identical old workers.
The runtime source tree now contains the replacement worker.

```sh
python3 -B tool/fixtures/tcp_tuple_reuse/android/build.py --out build/tuple-test.apk
```

Use the serial of the dedicated ARM64 emulator for every adb command. Install
that APK only there and grant its test VPN permission only on that emulator.
Launch a single trial with the command below. Substitute the desired arm and
set the bulk flag to true for a separate 60-second data transfer.

```sh
adb -s "$AVD_SERIAL" shell am start -W -S -n test.vless.tuple/.Launch --es arm patched --ez bulk false
```

Remove any previous receipt for that arm with the fixture's `run-as` identity
before a new trial. Poll for the new JSON via `run-as test.vless.tuple`.
Allow at least 70 seconds for the three-wave test. Only use fresh receipts.

1. Package the verified published worker as `libpublished.so`. Build
   `libstock.so` and `libpatched.so` from the same clean tun2socks revision
   `57550350c847`, tools and dependencies. Include the same `fixture.go.in`
   receiver in both local builds. Apply the gVisor change only to `patched`.
2. Run `published`, `stock` and `patched` separately using the shell launcher's
   `arm` extra. Collect each fresh `files/<arm>.json` before stopping the app.
   Each wave schedules 200 connections at 10/s. Attempts 100–119 reuse the first
   20 ports. The patched arm runs three waves with distinct port ranges.
   Compare the first wave directly. Check per-attempt failures, payload and EOF,
   peer errors, reply counts and worker liveness.
3. For throughput, run separately with boolean `bulk=true`. Inspect
   `files/<arm>-bulk.json` for 4,800 verified 64 KiB blocks, gaps and elapsed
   time. The target is 41.94304 Mbit/s for 60 seconds. A missing receipt is a
   failed trial. Remove the APK and discard the emulator.

The test receiver accepts one TUN descriptor via `tuple.sock` inside the app's
private 0700 directory and checks the marker, ancillary data and TUN flags.
The published binary reports a dirty source tree. Its local edits are unpublished,
so only the two controlled source builds isolate the patch. The default direct
mode excludes Xray. Both modes exclude remote servers, external test traffic
and production packaging.

## Optional published Xray check

Download the AAR and POM from [Maven Central](https://repo.maven.apache.org/maven2/dev/tfox/fluttervless/xray-android/26.11.9-protect2/)
into a new directory. Pass that directory to the builder with `--maven`.
The builder checks both SHA-256 digests pinned by consumer `f5ed9874`, compares
the published ARM64 tun2socks bytes, extracts Xray from the verified AAR and
checks the libraries in the signed APK. Check the installed base APK digest
against the local APK before testing.

```sh
python3 -B tool/fixtures/tcp_tuple_reuse/android/build.py \
    --out build/tuple-ws.apk --maven "$MAVEN_DIR"
adb -s "$AVD_SERIAL" shell am start -W -S -n test.vless.tuple/.Launch \
    --es arm patched --ez xray true --ez bulk false
```

In this mode, the TUN worker reaches a local authenticated SOCKS inbound.
The installed Xray binary runs as two distinct processes. Its client connects
to its server over loopback VLESS/WebSocket without TLS. The server sends only
to the existing authenticated loopback responder. There is no direct outbound.
The app and the fixture use the same [per-app TUN](https://developer.android.com/reference/android/net/VpnService.Builder#addAllowedApplication(java.lang.String))
restricted to one synthetic IPv4 destination. This does not exercise public
networks, production socket protection, TLS, routing or physical-device CPU.

The published arm runs one wave. Both controlled arms run six waves each
(1,080 new ports and 120 repeated connections). Allow 160 seconds for each
six-wave trial. Collect fresh `files/<arm>-ws.json` receipts and run the
60-second bulk check separately with `--ez bulk true`, producing
`files/<arm>-ws-bulk.json`. Rename each receipt on collection. Stop the test
package between trials and verify all three workers exited. Pass the receipts
in execution order to the exporter using a new output directory.

```sh
python3 -B tool/fixtures/tcp_tuple_reuse/android/report_ws.py \
    --check-patched --out "$REPORT_DIR" "$TRIAL_1" "$TRIAL_2"
python3 -B tool/fixtures/tcp_tuple_reuse/android/test_report_ws.py
```

The optional `--check-patched` requires both a patched churn receipt and a
patched bulk receipt. It exports the tables before rejecting a candidate with
incomplete delivery, failed connections, peer errors, a CPU sampling gap or a
full window at or above 50%. The bulk trial must reach 41.93 Mbit/s, report
progress in each of the first 60 completed seconds and stay below one second
between verified blocks. These gates apply to the candidate only. Inspect
the other arms separately. Without this flag the exporter checks receipt
structure and preserves the results without applying performance thresholds.
Duplicate start and finish timestamp pairs are rejected within one export.
Run a separate export for a new emulator.

Each sample checks executable, parent and birth tick, then uses
[process ticks and RSS pages](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html)
and [elapsed realtime](https://developer.android.com/reference/android/os/SystemClock#elapsedRealtimeNanos()).
RSS is an approximate resident count, including shared pages. The VPN RSS
peak uses the largest concurrent sum of tun2socks and Xray client RSS. It can
count shared pages twice. CPU uses one logical CPU as 100%. The VPN column
sums tun2socks and the Xray client in the
same interval. The Xray server and Java harness are excluded from that sum.
Means include EOF and the final partial interval. Bulk `prefix` columns use
the actual sample nearest 60 seconds with its measured time and byte count.
CPU peaks and counts at or above 50% use only 900–1,100 ms windows.
All intervals and verified byte deltas remain in the
windows CSV. Churn counts 16 bytes after the payload and EOF have both passed.
Bulk counts each verified 64 KiB block. Its rate ends at the final verified
block, with time through EOF listed separately. Additional timed churn receipts
split the wait for the full response from the subsequent wait for EOF. Blank
payload and EOF cells indicate that only the combined time was collected.

### Recorded API 35 ARM64 trials

The [trials](../../../../doc/release/evidence/udp-attribution-2026-12-15/android-ws-trials.csv),
[waves](../../../../doc/release/evidence/udp-attribution-2026-12-15/android-ws-waves.csv)
and [windows](../../../../doc/release/evidence/udp-attribution-2026-12-15/android-ws-windows.csv)
share the trial number. Trials 1–3 measured churn. Part of trial 3 overlapped a
host build. Trials 4–7 used stock, patched, patched and stock in that order.
Trial 8 used both published workers. Each of these five streams delivered all
300 MiB in 60.007–60.008 seconds. The client waited another 999–1,000 ms for
EOF. With only two bulk trials per controlled arm on one emulator, the CPU
measurements cannot establish a lasting improvement or rule out later spikes.

Trials 9–15 repeat churn with separate payload and EOF timestamps and identical
native binaries. The controlled arms run in reverse order. Across trials 1–15 all 5,400 new-port
connections succeeded. Repeated ports succeeded in 0/120 published, 0/240
stock and 240/240 patched attempts. The other attempts timed out on connect.
In trial 14 all 120 reused ports delivered the response within 9 ms. Waiting
for EOF added a median 1,001 ms across that trial's 1,200 responses. Xray's
[one-way defaults](https://github.com/XTLS/Xray-core/blob/v26.11.9/features/policy/policy.go#L120-L123)
are consistent with the EOF delay. The test does not vary those timeouts.

### Fresh ARM64 emulator, 16 December 2026

A separate API 35 ranchu image reran the signed timed APK. We verified its
signature and compared the base APK on the emulator with the local file.
Recompiling these Java sources with the pinned Android tools reproduced the
APK's `classes.dex` byte for byte.
The published ARM64 Xray matched the pinned Maven AAR. Both APK variants used
the same binary hashes, including the two locally built forwarders.

| Component | SHA-256 |
| --- | --- |
| Timed test APK | `0776b3d39e85a930c530bf37e2a5639236f6c79384c7f8e1a59c7e6343bd51cf` |
| Xray client and server | `6a4ef2ad1ae4294a111fb2726a9331193bad5b6216a7bdde92156e35bd01ce48` |
| Published forwarder | `5c34e81ee984ea655622f9cf19b54af826f461cd0e27fb4d0b4d18ce9edf309a` |
| Stock forwarder | `45733e869960d48739698288aa7e692e927494071bc6b52e06ecee441af1c49d` |
| Patched forwarder | `cd418b66b322bb6f353d549f4705ca5a3aede1283e05b490811387ed3a5e416a` |

The new [trials](../../../../doc/release/evidence/udp-attribution-2026-12-16/android-ws-trials.csv),
[waves](../../../../doc/release/evidence/udp-attribution-2026-12-16/android-ws-waves.csv)
and [windows](../../../../doc/release/evidence/udp-attribution-2026-12-16/android-ws-windows.csv)
restart the trial count. The published worker ran first, followed by six waves
with the patched worker, four 300 MiB streams and six stock waves. The last
timing column below excludes the subsequent wait for EOF.

| Trial / worker | Mbit/s | CPU first 60 s / peak 1 s | Peak summed RSS MiB | Max 64 KiB block ms |
| --- | ---: | ---: | ---: | ---: |
| 3 / stock | 41.9368 | 3.90 / 6.01% | 57.25 | 25 |
| 4 / patched | 41.9389 | 3.05 / 5.00% | 57.63 | 22 |
| 5 / patched | 41.9382 | 3.90 / 8.00% | 57.75 | 28 |
| 6 / stock | 41.9382 | 3.82 / 6.00% | 57.75 | 21 |

Across both emulators, the four patched streams verified all 1,200 MiB at
41.9383 Mbit/s on average. Their mean CPU over four 60-second prefixes was
3.65% (3.07% forwarder, 0.58% Xray client). The four stock streams averaged
41.9376 Mbit/s and 4.19% CPU. Trial 5 peaked above both stock runs on the
repeat emulator. The measured stream rates were effectively unchanged.
The paired sample remains too small to establish CPU savings.

The patched repeat verified 1,200/1,200 short exchanges. Its longest connect
took 7 ms and the slowest reused-port payload arrived within 19 ms of the
attempt. Median EOF wait was 1,001 ms. Across the two images the patched
worker verified 3,600/3,600 short connections, including 360/360 reused
ports. The published and stock workers timed out on every reused port
(140/140 and 360/360 respectively). All new-port controls succeeded.
These measurements cover TCP over the local VLESS/WebSocket chain only.
