# Android protect3 signed candidate, 20 December 2026

**This is a separate candidate test.** The [default build](https://github.com/XIIIFOX/flutter_vless/pull/35)
uses protect1 while [Central publication](https://github.com/XIIIFOX/flutter_vless/actions/runs/50622328516/attempts/2)
of protect3 is pending. The port reuse fix requires the new worker.
The [integration record](integration-1.1.8-2.md) describes the signed
Maven files, clean build and 60 s trial.

## Scope

The [consumer](https://github.com/XIIIFOX/flutter_vless/tree/92b34b62e241e23d0af16f879a56d2dd698d2acd)
resolved the signed [protect3 AAR](xray-android-v26.11.9-protect3.md)
without a runtime override. Release Example 1.1.8+123 used a local test
APK signature on an isolated Android 15 API 35 arm64 emulator.
The [external client](../../tool/fixtures/tcp_tuple_reuse/release/README.md)
bound to its VPN address. The local VLESS WebSocket TLS peer forwarded
traffic to the test TLS origin. No traffic generator ran inside the APK.
The local endpoint and emulator do not measure carrier performance.

## Delivery

The 10 s preflight delivered 50 MiB at 41.614 Mbit/s. The separate
[300 MiB run](evidence/android-protect3-2026-12-20/mixed01-bulk.csv)
reached 41.887 Mbit/s. Both short trials missed the speed criterion.
The [three waves](evidence/android-protect3-2026-12-20/mixed01-waves.csv)
all passed, with [resource samples](evidence/android-protect3-2026-12-20/mixed01-cpu.csv)
recorded separately. In both tests the last block was scheduled at the
nominal end. The measured duration includes delivery and verification.
No correction has been applied.

At 15:21:37 MSK the hour began. The origin and client verified
[18,000 indexed 1 MiB blocks](evidence/android-protect3-2026-12-20/hour-bulk.csv),
18,874,368,000 bytes in 3,600.057328 s at **41.942372 Mbit/s**.
All bytes, IDs and EOF matched. The longest interval between verified
blocks was 616.782 ms, ending at 3,077.094 s. The slowest group of
25 consecutive blocks in the non-overlapping series reached 38.246 Mbit/s.
No verified interval reached one second. This checks application delivery.
IP loss and TCP retransmissions were not independently measured.

The [36 waves](evidence/android-protect3-2026-12-20/hour-waves.csv) ran in
12 groups of three. Each wave scheduled ten connections per second for
20 seconds. The client confirmed a completed first exchange before every
reuse. Both endpoints verified all 6,480 fresh and 720 reused exchanges
during the download, with zero timeouts. P99 TCP connect took 4 ms,
maximum 52 ms across all exchanges and 9 ms for the reused ports.
Maximum time to the last response byte was 602 ms, including the delay
at the test origin. The longest complete exchange including EOF took
1,600 ms.

A fresh request after 189 s of idle time passed with the same worker PIDs.
The TUN connect completed within one millisecond. TLS finished at 971 ms,
the 8,192-byte response at 1,297 ms and EOF at 2,299 ms. The post-idle
request therefore took over a second to deliver its first response.
The protocol delay and the TLS setup are included. Keep this single cold
request separate from continuous-load delivery and connection timeouts.

## CPU and memory

The first sampler tracked Xray and tun2socks throughout the test.
The second started during minute 38. It included the VPN daemon,
its reaped children and a separate UI column. Both recorded CPU clock
ticks at 100 Hz and RSS using 4,096-byte pages. One logical core equals
100%. Intervals use guest uptime and retain only complete samples for
summary statistics. P99 uses nearest rank. Five-sample groups do not
overlap. The samplers start at different times and have different boundaries.
Reaped child CPU appears at collection time. Its attribution to the exact
second is approximate. No Go profiling hooks were added.

| Scope | Window | Samples | Mean | p99 | Peak | ≥50% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Xray + tun2socks | ~1 s | 3,576 | 9.532% | 20.792% | 50.476% | 1 |
| Xray + tun2socks | ~5 s | 715 | 9.532% | 19.048% | 32.625% | 0 |
| Plus daemon and reaped children, tail only | ~1 s | 1,344 | 12.451% | 26.733% | 61.983% | 2 |
| Plus daemon and reaped children, tail only | ~5 s | 268 | 12.461% | 22.727% | 35.593% | 0 |

The full-hour samples span 1.00–1.07 s. Mean CPU split into 4.711%
Xray and 4.821% tun2socks. The 1.05 s peak ended at 2,836.348 s.
Seven blocks arrived in this interval after three in the prior 1.07 s.
Xray accounted for 20 ticks and tun2socks for 33. CPU fell to 17.82%
in the next interval. No short wave was running. The maximum over five
sliding intervals also reached 32.625% over 5.18 s. There is one extra
interval in the full one-second series and four in the expanded tail.

The second sampler started at 2,245.328 s. In the 1.21 s peak it counted
17 Xray ticks, 38 tun2socks ticks and 20 reaped ticks. The next interval
measured 55.56% over 1.08 s. Together these capture the same event with
different boundaries and process coverage. The UI averaged another 0.25%
in the tail. The observations establish a short catch-up burst, with no
evidence isolating a host scheduling delay, GC pause or thermal event.

Summed worker RSS rose from a median 125.00 MiB in the first 60 samples
to 135.75 MiB in minutes 10–20 and 136.125 MiB in the final 60 samples.
The peak was 136.125 MiB. Mean CPU for consecutive ten-minute periods
was 8.59%, 8.50%, 8.55%, 8.84%, 12.24% and 10.46%. Retain the later
increase for comparison. Both worker PIDs and their start times remained
unchanged. This single run meets the hourly delivery and CPU percentile
[criteria](performance-acceptance.md). It does not exclude future spikes
or prove the absence of a leak.

The [worker data](evidence/android-protect3-2026-12-20/hour-cpu.csv)
and the [expanded tail](evidence/android-protect3-2026-12-20/hour-daemon-tail.csv)
use seconds from the response header. For an interval, divide the sum
of the applicable tick deltas by its width in seconds. Use `full_interval=1`
for load. RSS is a sum of process resident sets and can count shared pages
twice. The [ten-minute rows](evidence/android-protect3-2026-12-20/hour-windows.csv)
group CPU by interval end and delivery by consecutive groups of 3,000 MiB.

## Time from payload to EOF

The fixture waits 320 ms before sending the short response. After the
payload was complete, the median wait for EOF was a further 1,001 ms.
This is separate from TCP connection establishment and from a stall
in a continuous transfer. The [wave summary](evidence/android-protect3-2026-12-20/hour-latency.csv)
reports times from the start of each exchange, except for the close
columns, which measure the interval between payload verification and EOF.

A separate loopback control used two [standalone Xray processes](../../example/macos/Runner/xray/runtime-version.json)
on the host, a SOCKS5 client, [local protocol fixtures](../../tool/test_protocol_runtime_matrix.py)
and the same [TLS origin](../../tool/android_vless_soak_fixture.py).
It did not use the emulator, its TUN, or the Apple SDK. Each setting
ran five requests at ten per second. Every one of 105 requests passed
the token, ID, 5,120-byte request, 8,192-byte response and EOF checks.
The payload arrived within 323–415 ms. The table gives median additional
time to EOF in ms. The first four columns change only the server
`policy.levels.0.uplinkOnly` while the client keeps its default. The last
three change only the client with the server fixed at zero.

| Transport | Default | Server 0 s | Server 1 s | Server 2 s | Client 0 s | Client 1 s | Client 2 s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| REALITY Vision | 2,002 | 1,001 | 2,003 | 3,002 | 0.091 | 1,001.244 | 2,001.104 |
| WebSocket TLS | 1,002 | 1,000 | 1,001 | 1,001 | 0.136 | 1,001.133 | 2,001.190 |
| XHTTP H2 | 2,003 | 1,001 | 2,002 | 3,002 | 0.093 | 1,001.089 | 2,001.168 |

This reproduces the one-second WebSocket close delay without Android.
Changing the client timer affects that delay in the control. This does
not isolate every layer of the Android path. Zero was only a test value.
Forcing it in the library could truncate traffic after a half-close.
