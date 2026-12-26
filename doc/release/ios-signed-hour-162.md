# iPhone 13 Pro Max, signed Release 162, 20 December 2026

See the [signed 164 and 165 follow-up](ios-signed-hour-165.md) for
the same load with the optimized iOS library and queue recovery.

**Delivery passed. Sustained CPU exceeded the [release criteria](performance-acceptance.md).**
Keep iOS performance open. This test uses one local UDP association and cannot
predict the CPU cost of streaming TCP or a remote connection.

## Tested build

The real iOS Network Extension on the phone ran the signed `XrayTunnel.appex`
from Release Example 162 with Xray 26.11.9-r2 and bundled HEV 2.15.0. Its
entire signed bundle compared byte-for-byte equal in the ordinary app and
in the temporary traffic host. The extension executable SHA-256 was
`fd71aefd030315689ae6c4a221755fe6670d9cfa01924e8b440eda5a888b538d`.
The extension source corresponds to `2e6b3306`.

The temporary app runs the local endpoint and VLESS WebSocket/TLS peer.
The extension handles traffic through the OS VPN interface. No provider
diagnostic hooks were added. After the run the test connection stopped,
the dedicated profile was restored, the provider exited and the ordinary
Release 162 was installed over the test host. The device reported the
expected app directory and build. No app data was erased.

## Delivery and resource measurements

The [numeric receipt](evidence/ios-162-2026-12-20/receipt.json) and
[100 ms receive counts](evidence/ios-162-2026-12-20/delivery.csv) cover
3,600.000621 seconds. The sender offered 4,096 numbered 1,280-byte payloads
per second in groups of eight. Every one of 14,745,600 packets arrived in
order exactly once. There were zero corrupt, unsent, missing or misdirected
packets. The receiver verified 18,874,368,000 bytes at 41.943033 Mbit/s.
The longest delivery gap was 47.117 ms. All 36,000 load bins contained
packets. The unused ten seconds of reserved drain bins contained none.

[Activity Monitor intervals](evidence/ios-162-2026-12-20/intervals.csv)
are from Instruments attached over USB to the single extension process.
Each row gives the interval end relative to trace start, elapsed width,
CPU deltas in ns, sampled memory in bytes and event deltas. One logical
CPU equals 100%. Use 100 times the sum of user and system time divided
by elapsed time, weighted by duration. P99 uses nearest rank. The trace
and sender have independent time origins. Traffic columns below are aligned
to sender time and resource columns to the nearest interval ending in that
ten-minute slice of trace time. They are unsuitable for packet-level timing
correlation.

| Minutes | Packets | User CPU % | System CPU % | Total % | Peak % | Intervals ≥50% / total | Median footprint MiB | Median RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–10 | 2,457,600 | 22.18 | 47.48 | 69.66 | 93.62 | 428 / 583 | 18.24 | 46.28 |
| 10–20 | 2,457,600 | 18.75 | 39.28 | 58.03 | 93.34 | 302 / 585 | 20.55 | 36.08 |
| 20–30 | 2,457,600 | 24.82 | 57.56 | 82.38 | 90.84 | 585 / 585 | 20.03 | 36.63 |
| 30–40 | 2,457,600 | 24.62 | 57.21 | 81.83 | 89.27 | 586 / 586 | 19.92 | 36.98 |
| 40–50 | 2,457,600 | 24.51 | 57.68 | 82.19 | 90.56 | 585 / 585 | 19.72 | 36.64 |
| 50–60 | 2,457,600 | 24.47 | 57.73 | 82.20 | 92.97 | 586 / 586 | 19.77 | 35.97 |

The 3,510 intervals ending within the first hour of the trace averaged
76.045%. Including the two trailing shutdown samples gives **76.005%**
over 3,601.745 s. The median interval was 1.024 s, range 0.983–1.080 s.
P99 was 88.61%, peak 93.62% over 1.028 s ending at 523.877 s. There were
3,072 intervals at or above 50%. The 702 complete groups of five samples
had p99 85.90% and peak 87.89% over 5.173 s. Both tail samples are retained.
The [short pilot trace](evidence/ios-162-2026-12-20/pilot.csv) captured
24.525 s of a separate 60 s transfer and averaged 79.91%.

Peak physical footprint was 23.47 MiB and RSS peaked at 48.39 MiB.
Median footprint in the first and last 60 samples was 16.85 and 20.16 MiB.
The last forty minutes show no continuing footprint growth. A single
association cannot rule out retention during connection churn. HEV
reserves buffers for the shared 4,000-byte capability on both platforms.
Test many simultaneous iOS UDP associations separately before inferring
memory costs for that case.

## What the trace supports

The OS thermal state was nominal until 407.81 s, fair until 1,777.81 s,
and nominal again through shutdown. Compare two spans with the same
reported fair state and the same offered load. Numbers use intervals
ending inside each span.

| Trace seconds | CPU % | Context switches/s | Interrupt wakeups/s | Unix system calls/s |
| --- | ---: | ---: | ---: | ---: |
| 700–960 | 32.74 | 16,703 | 6,465 | 36,607 |
| 1,000–1,260 | 83.00 | 18,884 | 7,978 | 39,101 |

CPU time increased much more than the call count. The higher regime
persisted after the OS returned to nominal. The trace identifies neither
a temperature trigger nor a particular native worker. It provides no
Go heap, GC, per-worker CPU, core frequency or scheduler placement data.
The [previous diagnostic hour](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/udp-transfer-and-close.md#one-hour-on-the-physical-phone)
reported 43.75% mean CPU with different builds and instrumentation.
The observed difference cannot isolate the effect of the HEV changes.
The next comparison should alternate both release bundles under the same
external sampler and compare with a no-sampler control before attributing
the difference to the library.
