# Mobile UDP queue recovery, 16 December 2026

The [Mac failure](udp-transfer-and-close.md#an-hour-on-the-guarded-forwarding-path)
left a nonzero count of socket writes that HEV never read. The diagnostic
bridge then used the socket for the rest of the association. The mobile
audit checked whether temporary pressure could likewise cause a lasting
change in how subsequent datagrams are delivered.

| Path | Finding | Check |
|---|---|---|
| Ordinary iOS | The [Swift package](../../ios/flutter_vless/Package.swift) selects Xray iOS 26.11.9 r1 and Tun2SocksKit 5.15.0 by default. The private channel registry is absent. | No pressure marker in the local arm64 Xray archive. |
| Grouped iOS diagnostic SDK | A full queue permanently disabled grouping for that pair. This differed from the Mac proof failure but had the same performance risk. | Reproduced by the existing accepted-prefix test. The new candidate handled a 350 ms reader pause and resumed grouping on the same pair. |
| Ordinary Android | [Xray](../../packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/flutter_vless/xray/core/XrayCoreManager.kt) and [tun2socks](../../packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/flutter_vless/xray/service/XrayVPNService.kt) run separately. No shared channel registry or unacknowledged spill count. | Source review. No shipping binary changes. |
| Android adaptive queue | The [overlay](../../third_party/tun2socks-udp-queue/README.md) changes socket capacity. Its final flag stops capacity checks and leaves reads enabled. | Both the socket and the wrapper delivered 64/64 subsequent datagrams after a forced overflow on the host. |

These are local tests and an unsigned SDK build. No mobile VPN or Mac VPN
was started or reconfigured. The [earlier iPhone hour](udp-transfer-and-close.md#one-hour-on-the-physical-phone)
used another binary and recorded zero queue errors. It gives no evidence
that a queue overflow caused its CPU spike. The Android worker test below
uses the host UDP stack and does not measure Android kernel performance.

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

The full build produced an unsigned arm64 framework with SHA-256
`2913a7767bac3986d43312353d01d772716db49b59dc5f98b06474bb57310d5d`.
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
