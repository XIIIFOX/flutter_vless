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

## Short TCP connections during steady UDP

Build a separate combined APK from the same clean ARM64 candidate. Use the
private emulator setup above. The observer checks the APK digest and the
presence of the combined workload before launching either test.

```sh
python3 -B build.py --workers "$OUT/workers.apk" --candidate "$OUT/libcandidate.so" \
  --combined --out "$OUT/combined.apk"

# With combined.apk installed and approved on the private emulator
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/combined.apk" --out "$OUT" --arm candidate --label mixed-screen \
  --combined --seconds 120
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/combined.apk" --out "$OUT" --arm candidate --label mixed-hour \
  --combined --seconds 3600
python3 -B report.py --out "$TABLES" --require-combined-hour \
  "$OUT/mixed-screen.json" "$OUT/mixed-hour.json"
```

The two-minute screen schedules waves at 10, 40 and 70 seconds. The
one-hour run uses 20, 40 and 55 minutes from the UDP start clock. Each
wave attempts 200 TCP exchanges in 20 seconds. Attempts 100–119 reuse
the source ports of attempts 0–19. The other 180 use distinct ports.
Each attempt must start in its assigned 100 ms slot. The scheduler records
a missed slot instead of sending a catch-up burst. The client checks a
16-byte response containing a fresh trial nonce and the attempt index,
then checks EOF. Any error, missing reply, missed slot or exchange taking
at least one second fails the trial. A new TCP connection exercises the
network path through a live VPN. Restarting the VPN itself remains a
separate test.

Both loads share the same per-app TUN, tun2socks, Xray client, VLESS/WS
server and authenticated loopback SOCKS endpoint. After the UDP challenge
succeeds, the original TCP test peer accepts subsequent CONNECT requests
on that listener. The UDP control socket stays open. The UDP sender and
server use the `steady` configuration throughout. TCP sends and replies
have their own counters. The 5 MiB/s check applies to UDP alone.

The reporter writes `android-udp-combined-{trials,windows,waves,tcp,drops}.csv`.
The windows flag any overlap with a scheduled TCP wave and count actual
starts and verified completions by monotonic timestamps. A completion may
land in the following window. The wave table reports CPU, RSS and minimum
UDP rate across the one-second samples that intersect its scheduled span.
The TCP table retains every attempt with connect, payload and total
elapsed time and the one-second window containing its start. Slots 0–19
are the original connections for the reused slots 100–119. Compare those
pairs by wave and slot. The table excludes ports and absolute timestamps.
A failed UDP or peer check still rejects the entire trial even when every
individual wave passes. The `--require-combined-hour` gate rejects a
screen alone. Keep failed attempts and report combined receipts separately
from standalone controls.

### Isolating client-side TCP shutdown

The combined APK keeps the client's write side open through the full echo
and EOF. Build a separate test APK with `--combined --half-close` to call
`shutdownOutput()` immediately after the 16-byte request. The client
continues to require the exact payload, EOF without trailing bytes and
total duration strictly below one second. The SOCKS responder, published
Xray binaries, policy levels, timeouts and steady UDP workload stay fixed.
Neither build modifies production socket behaviour.

```sh
python3 -B build.py --workers "$OUT/workers.apk" --candidate "$OUT/libcandidate.so" \
  --combined --half-close --out "$OUT/half-close.apk"

# Use the separate verified APK on the dedicated emulator.
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/half-close.apk" --out "$OUT" --arm candidate --label half-close120 \
  --combined --half-close --seconds 120
python3 -B report.py --out "$TABLES/half-close" --require-half-close "$OUT/half-close120.json"
```

For the hour use a fresh label and `--seconds 3600`. Require both
`--require-combined-hour` and `--require-half-close` in the report.
The observer checks the installed APK and DEX variant before launch.
The report checks the client shutdown timestamp between connect and payload
and the EOF timestamp between payload and final close on every successful
half-close exchange. It keeps the original control files and emits separate
`android-udp-half-close-*.csv` tables. Use one report call per variant.

Each variant also produces a `-phases.csv` table. Compare `payload_ms`,
`post_payload_ms` and `total_ms` across variants. The post-payload interval
includes the local socket close. Only the half-close build records
`eof_wait_ms` and `local_close_ms` separately. The `ge1s` flag includes
the complete exchange. Report failed and skipped slots from the TCP table
alongside the timing distribution. A successful half-close experiment
cannot qualify clients that keep their write side open.

### Paired VLESS client timer control

The full-duplex pair isolates the client timer suggested by the
[Windows tests](../../../../doc/release/udp-sustained-and-channels.md#isolating-the-client-timer).
Both builds retain the original one-second exchange gate, body and EOF
checks. Each gives the TCP clients and responder 32 workers. At 10 new
connections per second a two-second timer plus connection setup can
keep 21 exchanges active. The original 16-slot controls cannot sustain
that test. The additional responder thread only accepts connections.

* `--combined --client-pool32` keeps the default VLESS configuration.
* `--combined --client-uplink2` duplicates the default loopback VLESS
  outbound and selects that copy for TCP only. In this configuration
  Xray reads the user level from `vnext[0].users[0].level`. The copy
  uses level 1 with `uplinkOnly=2`. The existing default UDP outbound
  stays at level 0. The server configuration stays the same.

Build one APK per variant and use fresh labels. The following commands
illustrate one arm. Repeat with `MODE=client-uplink2` after swapping the
verified disposable APK. The ordinary combined and half-close APKs keep
their original pool sizes and policies. All client controls are mutually
exclusive.

```sh
MODE=client-pool32
python3 -B build.py --workers "$OUT/workers.apk" --candidate "$OUT/libcandidate.so" \
  --combined "--$MODE" --out "$OUT/$MODE.apk"

# Use this arm's APK on the dedicated emulator.
python3 -B observe.py --port "$PORT" --serial "$SERIAL" --avd "$AVD" \
  --apk "$OUT/$MODE.apk" --out "$OUT" --arm candidate --label "$MODE-120" \
  --combined "--$MODE" --seconds 120
python3 -B report.py --out "$TABLES/$MODE" "--require-$MODE" "$OUT/$MODE-120.json"
```

Compare the two sets of `android-udp-$MODE-phases.csv` rows by wave and
slot. Check attempts, missed slots and payload times before attributing
any shift in the post-payload interval to the timer. The reporter records
the requested client policy, not a readback from Xray. A delay exceeding
the gate causes a failed trial and a nonzero exit even when expected.
