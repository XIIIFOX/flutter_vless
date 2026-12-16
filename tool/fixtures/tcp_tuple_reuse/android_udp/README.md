# Android UDP and TCP tuple candidate

This harness uses a disposable API 35 ARM64 ranchu emulator. It installs no code
into Example or a released library. Run it in a new AVD with its own data
directory, [no snapshots](https://developer.android.com/studio/run/emulator-commandline)
and a private ADB server. The manifest requires the launcher to have the DUMP
permission. Android's [per-app VPN](https://developer.android.com/develop/connectivity/vpn)
covers this package and the single synthetic destination 198.18.0.10/32.
The Android service checks that the challenge comes from 10.77.0.2.
Each trial starts its own tun2socks process and two published Xray processes.
The client sends UDP over VLESS/WebSocket to an Xray server on loopback.
The server uses a local authenticated SOCKS UDP ASSOCIATE. The peer validates
the command, destination, initial nonce and reply before starting. It never
resolves or dials a destination.

## Build and run

Use the [TCP fixture prerequisites](../android/README.md) with the verified
Maven AAR and POM. Use a fresh output directory and set `ANDROID_HOME`.
The original stock and patched forwarders, Xray and the controlled receiver
each have pinned ARM64 SHA-256 checks. The build reuses the TCP fixture's
manifest and worker counter implementation. It enables UDP on its SOCKS
listener and records a checkpoint at every sample.

```sh
python3 -B ../android/build.py --maven "$MAVEN_DIR" --out "$OUT/workers.apk"
python3 -B queue_build.py --maven "$MAVEN_DIR" --out "$OUT/libqueue.so"
python3 -B build.py --workers "$OUT/workers.apk" --queue "$OUT/libqueue.so" --out "$OUT/udp.apk"
python3 -B test_report.py
```

Install only in your dedicated, empty emulator. Check the AVD name, API level,
ABI and the test identity before granting VPN approval there. Run the observer
with the exact installed APK and a unique label per trial. It verifies the
emulator and base APK hash before starting. It archives the test app's previous
receipt under a distinct filename. It checks the worker identities in the
guest and reads only this package's socket drop totals. A second observer
must not share this emulator.

```sh
adb -P "$PORT" -s "$SERIAL" emu avd name
adb -P "$PORT" -s "$SERIAL" install "$OUT/udp.apk"
adb -P "$PORT" -s "$SERIAL" shell appops set test.vless.tuple ACTIVATE_VPN allow
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/udp.apk" --out "$OUT" --arm guard --seconds 10 --label b1
python3 -B report.py --out "$TABLES" "$OUT/b1.json"
```

After testing, remove the disposable APK, stop the dedicated AVD and its private
ADB server and discard its data. No changes to host networking are needed.

## Scenarios and interpretation

| Arm | Forwarder | SO_RCVBUF policy | Injected reader delay |
| --- | --- | --- | --- |
| stock | Controlled upstream | Unchanged | None |
| patched | TCP tuple change | Unchanged | None |
| readback | Instrumented patched | Verify unchanged | None |
| pause | Instrumented patched | Verify unchanged | 40 ms |
| guard | Instrumented patched | Request 256 KiB | 40 ms |
| tuned | Instrumented patched | Request 256 KiB | None |

The four instrumented arms share one executable. Only the authenticated
loopback proxy with the designated test address and port is eligible. A single
reader owns each association. After 32 packets arrive within 100 ms the receiver
reads SO_RCVBUF. For guard and tuned it requests 262,144 bytes on this socket
and verifies the effective 524,288 bytes using getsockopt. Android uses the
Linux [socket buffer convention](https://man7.org/linux/man-pages/man7/socket.7.html).
There is no change to global limits. This experiment handles one association.
A general-purpose implementation must also account for concurrent associations.

For the negative control the reader waits after the challenge and 8,192
downlink packets. The sender, other processes, group size and load continue
unchanged. Repeat pause, guard, guard, pause. A control that loses packets exits
nonzero. The observer retains the receipt. The report writes all tables and
also exits nonzero if any included trial failed, including negative controls.
For sustained verification use tuned with 3,600 seconds and no injected delay.

Every second the peer offers 4,096 packets of 1,280 bytes in groups of eight.
The absolute schedule permits at most 32 groups per 31.25 ms during recovery.
The target is 41.94304 Mbit/s. A nonce, sequence number and full byte comparison
verify each reply. A bit set tracks unique IDs. At one hour the expected volume
is 14,745,600 datagrams or 18,874,368,000 bytes. The counter is a Java AtomicLong.
Rates use the larger of the requested duration and the time to the last actual
send or verified receive. A separate drain interval catches late arrivals.

The app reads the three child processes' [user and kernel ticks](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html)
and RSS pages once a second with [elapsedRealtimeNanos](https://developer.android.com/reference/android/os/SystemClock).
It verifies PID birth, parent and executable. CPU percentages use actual elapsed
time and a single logical CPU as 100%. The client VPN total includes tun2socks
and the client Xray. The extra Xray server is a separate load generator cost.
The Java fixture and emulator host are outside this metric. Summed RSS can count
shared pages multiple times. The 1 s and 5 s peaks use aligned, non-overlapping
windows. A conservative additional gate charges all client drain ticks to the
last full second. Keep missing, unsent, duplicates, corruption and reordering
separate. A passing run requires all packets in order, at least 41.93 Mbit/s,
no verification gap of one second and every CPU gate strictly below 50%.

Each live checkpoint contains counts and no packet payload. The host retrieves
new rows approximately once a minute and verifies the completed receipt against
them. The guest-wide UDP InErrors and RcvbufErrors are cumulative counters.
Per-socket drops use the application UID, socket inode and owning process.
No address, PID or inode is exported to the tables. Compare counter deltas
within a trial. A missing socket observation cannot be interpreted as zero.

## Clean candidate and TCP regression

The clean build uses the same pinned TCP patch and the
[Android Go overlay](../../../../third_party/tun2socks-udp-queue/prepare.py).
It has no delay or logging hooks in tun2socks. The launcher and the reporter
keep the arm name `candidate` separate from `patched`, `stock` and the
instrumented modes. The worker digest must match on build and observation.
Each APK has a disposable signing identity. Use a fresh installation for each
APK, saving the previous app's evidence before removing that fixture.

```sh
python3 -B queue_build.py --candidate --maven "$MAVEN_DIR" --out "$OUT/libcandidate.so"
python3 -B build.py --workers "$OUT/workers.apk" --candidate "$OUT/libcandidate.so" \
  --out "$OUT/clean-udp.apk"
python3 -B build.py --workers "$OUT/workers.apk" --candidate "$OUT/libcandidate.so" \
  --tcp --out "$OUT/clean-tcp.apk"

# With clean-udp.apk installed and approved on the private emulator
for label in c1 c2
do
  python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
    --apk "$OUT/clean-udp.apk" --out "$OUT" --arm candidate --seconds 60 --label "$label"
done
python3 -B report.py --out "$TABLES" "$OUT/c1.json" "$OUT/c2.json"

# With clean-tcp.apk installed and approved on the private emulator
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/clean-tcp.apk" --out "$OUT" --arm candidate --tcp --label tcp
python3 -B report_tcp.py --out "$TABLES" "$OUT/tcp.json"
```

The TCP build retains the original six waves, 200 connections each. Each wave
reuses the first 20 ports after ten seconds. The validator uses the original
TCP receipt checks with the candidate name added to a private allow-list.
Both clean workloads verify delivery and CPU. Only the diagnostic worker can
attribute a particular trial to a measured change in receive capacity.
The [Android evidence](../../../../doc/release/evidence/sustained-2026-12-16/android.md)
records each run and the controls that lost packets.

## Separate sender and server controls

The optional pressure APK reuses the clean worker. It changes only the test
fixture. The sender waits 45 or 136 ms before zero-based datagram 8,192 in each
short trial. There is no signal, pause or instrumentation inside either
Xray process or the client worker. Receipts measure the actual source delay
and maximum packets in sliding 10 ms and 100 ms windows. Sending timestamps
follow successful UDP writes. Receiving timestamps follow reads that pass
the full payload and uniqueness checks.

| Mode | Server SO_RCVBUF request | Extra minimum group interval | Sender pause |
| --- | ---: | ---: | ---: |
| burst | Default | None | 45 or 136 ms |
| buffer | 262,144 B | None | 45 or 136 ms |
| paced | Default | 976,563 ns | 45 or 136 ms |
| both | 262,144 B | 976,563 ns | 45 or 136 ms |
| steady | 262,144 B | 976,563 ns | None |
| narrow | 8,192 B | None | 45 or 136 ms |

The default catch-up policy still limits 32 groups per 31.25 ms. The
additional spacing in paced, both and steady permits up to twice the
nominal rate between consecutive groups. The group size, aggregate count,
absolute deadlines and test duration stay fixed. A group left unsent at
the deadline fails the trial. A late send or verified receive also fails
the pressure gate even if the rounded rate still looks on target.

The request belongs to the test Xray server's loopback SOCKS outbound
only. In the pinned Xray code, `proxy/socks/client.go` dials the UDP relay,
`transport/internet/system_dialer.go` installs the socket control and
`transport/internet/sockopt_linux.go` checks GOOS and the network prefix.
The published ARM64 binary reports `GOOS=android`. The filter uses
`system=android`, `network=udp`, level 1 and option 8. A separate local
[DatagramSocket control](https://developer.android.com/reference/java/net/DatagramSocket)
checks Android's readback independently. An accepted configuration alone
cannot establish that Xray received the requested capacity. The optional
narrow arm provides a negative control for the server without an intrusive
inspection of its file descriptors.

```sh
python3 -B build.py --workers "$OUT/workers.apk" --candidate "$OUT/libcandidate.so" \
  --pressure --out "$OUT/pressure.apk"

# With pressure.apk installed and approved on the private emulator
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/pressure.apk" --out "$OUT" --arm candidate --label burst1 \
  --pressure burst --pause-ms 45 --seconds 10
python3 -B report.py --out "$TABLES" "$OUT/burst1.json"

# Separate one-hour trial with the server request, paced catch-up and no pause
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/pressure.apk" --out "$OUT" --arm candidate --label steady-hour \
  --pressure steady --seconds 3600
python3 -B report.py --out "$TABLES" "$OUT/steady-hour.json"
```

Keep pressure receipts in a separate report from the ordinary candidate
runs. The reporter writes `android-udp-pressure-*.csv`. Negative outcomes
are recorded and return an error status.
