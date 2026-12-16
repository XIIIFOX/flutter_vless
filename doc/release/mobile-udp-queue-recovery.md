# Mobile UDP queue recovery, 16 December 2026

The [Mac failure](udp-transfer-and-close.md#an-hour-on-the-guarded-forwarding-path)
left a nonzero count of socket writes that HEV never read. The diagnostic
bridge then used the socket for the rest of the association. The mobile
audit checked whether temporary pressure could likewise cause a lasting
change in how subsequent datagrams are delivered.

| Path | Finding | Check |
|---|---|---|
| Ordinary iOS | At `690c0941` the default HEV came from Tun2SocksKit 5.15.0. The private channel registry is absent. | The [ordinary HEV follow-up](apple-ordinary-udp.md) reproduces a separate one-way UDP failure and changes the [Swift package](../../ios/flutter_vless/Package.swift) default on the test branch. |
| Grouped iOS diagnostic SDK | A full queue permanently disabled grouping for that pair. This differed from the Mac proof failure but had the same performance risk. | Reproduced by the existing accepted-prefix test. The new candidate handled a 350 ms reader pause and resumed grouping on the same pair. |
| Ordinary Android | [Xray](../../packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/flutter_vless/xray/core/XrayCoreManager.kt) and [tun2socks](../../packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/flutter_vless/xray/service/XrayVPNService.kt) run separately. No shared channel registry or unacknowledged spill count. | Source review. No shipping binary changes. |
| Android adaptive queue | The [overlay](../../third_party/tun2socks-udp-queue/README.md) changes socket capacity. Its final flag stops capacity checks and leaves reads enabled. | Both the socket and the wrapper delivered 64/64 subsequent datagrams after a forced overflow on the host and in the emulator. |

The iOS candidate was tested on the host and built unsigned. Android
also ran its per-app VPN on a disposable emulator. The Mac VPN and the
physical phone were untouched. The [earlier iPhone hour](udp-transfer-and-close.md#one-hour-on-the-physical-phone)
used another binary and recorded zero queue errors. It gives no evidence
that a queue overflow caused its CPU spike.

## Private iOS candidate

The [builder](../../tool/fixtures/ios_owned_profile/build_udp_attribution_sdk.sh)
keeps the original `--grouped` control. Only `--grouped-pressure` applies
the [iOS patch](../../tool/fixtures/ios_owned_profile/ios_pressure_sdk.py)
to a fresh copy after verifying the three input hashes and running the
original tests. The shared iOS and Mac registry template stays unchanged.

The [bounded wait](../../tool/fixtures/ios_owned_profile/ios_pressure.c.in)
retains the unsent suffix in its existing Go writer. A condition variable
releases the registry lock. The Go send lock preserves ordering, while
close can acquire its own lock and cancel the wait. The writer verifies
both generation tokens after waking. An empty rearmed receiver gets a
new real socket head. The existing limit is 128 frames per pair and
256 total, with a compile-time 448 KiB limit on registry storage.

Each uninterrupted full episode gets one 750 ms wait budget. A timeout
with no room returns zero bytes and `ENOBUFS`. More refusals are counted
without another sleep until capacity returns. A late read can still
resume grouping. A refused write remains a failed delivery. No timeout
creates credit for an unread frame. The reporter requires all recorded
waits to have resumed and no rejection, expiry or cancellation at the end
of a successful run. Delaying the sender could fill an upstream socket.
This needs a separate end-to-end device measurement.

The [Go race suite](../../tool/fixtures/ios_owned_profile/ios_pressure_test.go.in)
ran four times with the real SOCKS encoder and C registry. The original
control retained its expected permanent fallback. The candidate tested
136 ordered replies including a partially accepted eight-packet group,
shared capacity across three associations, timeout with repeated refusal,
and cancellation from each endpoint. Each successful drain accepted a
new grouped burst. The timeout case checked that neither refused write
was credited. The independent HEV test passed all 15 Darwin scheduler
and kqueue cases. Its local output and connection setup use test doubles.
The host test does not exercise all extension or radio behavior.

There was a second failure at startup. With a 4 KiB socket, 128 native
writes could leave 124–125 replies outstanding after 896 further
exchanges. Only one native proof is now sent. The registry withholds
subsequent frames until that head matches and discards them if it fails.
The [startup test](../../tool/fixtures/ios_owned_profile/ios_pressure_test.go.in)
also checks grouping after drain. ASan/UBSan and TSan covered 64 reuse
cycles with 8–1,536 byte messages.

The final unsigned arm64 framework has SHA-256
`3f0ee20fd25c7eade9903efd642b42f5ecb8bff622272562ea0382d32c72941e`.
Only the candidate contained the `queue_pressure_rejected` marker.
Both control frameworks and the local ordinary archive lacked it.

Run on macOS with the pinned Go 1.27.3 toolchain and a fresh output
directory. Supply the verified HEV channels-wait source produced by
[hev_channels_wait.py](../../tool/fixtures/ios_owned_profile/hev_channels_wait.py).

```sh
F=tool/fixtures/ios_owned_profile
bash "$F/build_udp_attribution_sdk.sh" "$OUT" --grouped-pressure
python3 -B "$F/test_ios_pressure_hev.py" "$OUT/grouped-pressure/routing" "$HEV_WAIT_SOURCE"
python3 -B -m unittest discover -s "$F" -p 'test_report_udp*.py'
```

## Android source check

The [host probe](../../tool/fixtures/tcp_tuple_reuse/android_udp/queue_recovery.py)
uses the port-reuse candidate's private tun2socks source and the pinned
Android overlay. The receiver starts with a 64 KiB buffer and stops
reading during 2,048 sends of 1,280 bytes. In all three repetitions on
each path, 49 packets were read and 1,999 went missing during this
intentional overload. The subsequent read deadline establishes the end
of the observed burst. Both paths delivered the next 64 numbered packets
on the original socket in order and with exact payloads. Adaptive sizing
was exercised and the capacity reservation returned to zero on close.
The overlay's authenticated SOCKS test also checks that control EOF
unblocks a pending read, following the [Go PacketConn contract](https://pkg.go.dev/net@go1.27.3#PacketConn).

The probe requires actual loss in the negative control. Counts depend on
the host. It checks recovery in isolation without a running TUN or Xray.
Use the prepared `patched` directory from the
[Android worker harness](../../tool/fixtures/tcp_tuple_reuse/android_udp/README.md).

```sh
python3 -B tool/fixtures/tcp_tuple_reuse/android_udp/queue_recovery.py "$ANDROID_WORKER"
```

## Android API 35 arm64 emulator

The same [worker probe](evidence/udp-progress-2026-12-16/android-recovery/socket-recovery.csv)
read 29/2,048 in the intentionally unserviced burst and then 64/64 in
order in each of six runs. Both implementations recovered on the same
association and released all reservations. Build using Go 1.26.3 and
NDK 28.2.13676358. Run only on a dedicated test emulator.

```sh
F=tool/fixtures/tcp_tuple_reuse/android_udp
python3 -B "$F/queue_recovery.py" "$ANDROID_WORKER" --android-out "$OUT/recovery.test" \
  --cc "$NDK_BIN/aarch64-linux-android26-clang"
adb -s "$TEST_EMULATOR" push "$OUT/recovery.test" /data/local/tmp/fv-queue-replay.test
adb -s "$TEST_EMULATOR" shell 'chmod 700 /data/local/tmp/fv-queue-replay.test && /data/local/tmp/fv-queue-replay.test -test.count=3 -test.run=^TestFVQueueRecovery$ -test.v'
```

The [VPN fixture](../../tool/fixtures/tcp_tuple_reuse/android_udp/README.md#separate-sender-and-server-controls)
uses a per-app route and a real Xray pair. In each 30 s run the source
paused for 136 ms before ID 8,192. The worker stayed identical. The
buffer setting applies only to the fixture server. Pacing controls how
quickly the source catches up. CPU and RSS include the client and
tun2socks, excluding the traffic generator and peer.

| Server buffer and sender | Trials | Lost / sent | CPU mean % | Peak 1 s % | Peak RSS MiB |
|---|---:|---:|---:|---:|---:|
| 8 KiB, burst | 1 | 614 / 122,880 | 10.10 | 14.00 | 59.13 |
| Default, burst | 1 | 257 / 122,880 | 10.13 | 13.00 | 58.88 |
| 256 KiB, burst | 1 | 33 / 122,880 | 10.20 | 13.00 | 59.63 |
| Default, paced | 3 | 0 / 368,640 | 10.20–12.33 | 24.01 | 59.75 |
| 256 KiB, paced | 3 | 0 / 368,640 | 10.03–10.87 | 15.00 | 59.25 |

[Socket counters](evidence/udp-progress-2026-12-16/android-recovery/android-udp-pressure-drops.csv)
assign the lost packets to the server and final reader respectively
as 614 + 0, 247 + 10 and 0 + 33. The client and TUN counters stayed
at zero. The first default paced run finished 0.184 ms after the
deadline and remains a [failed trial](evidence/udp-progress-2026-12-16/android-recovery/android-udp-pressure-trials.csv).
All three paced 256 KiB trials met the deadline at 41.94304 Mbit/s.

The separate [120 s mixed trial](evidence/udp-progress-2026-12-16/android-recovery/android-udp-client-pool32-fin-on-trials.csv)
delivered 491,520/491,520 datagrams and 600/600 TCP replies across
three waves. Mean CPU was 10.08%, peak 14.00%, peak RSS 67.13 MiB,
longest verification gap 7.60 ms. These are diagnostic pilots under
emulation. Their sender and server settings do not change app defaults.
