# Windows CPU peaks and memory after load

16 December 2026 · Windows Server x64 · published Xray 26.11.9-r1

## Regression case

The [separate GC control](https://github.com/XIIIFOX/flutter_vless/actions/runs/49860400268/job/153643340613)
ran two three-minute VPN loads, each followed by five minutes with
the generator stopped. The first idle period on Server 2025 contains
a single high one-second sample. The interval ended at offset 196 s.
Its measured duration was 0.985 s. The sum of CPU-time deltas was
0.78125 s, giving **79.31%** of one core. Xray used 11.10% and
tun2socks 68.21%. The highest rolling five-second result was 24.06%.

The generator verified zero bytes during this pause. Between offsets 192
and 199, VPN download counters advanced by 32,440,424 bytes (30.94 MiB).
The counters update asynchronously. The increase does not identify the
application or make this a measurement at the controlled rate. The
tun2socks GC sequence advanced from 588 to 618 between offsets 195 and 197.
That coincidence cannot attribute CPU time to GC. No permanent stall
followed. The same processes verified all 900 responses in the next load.

The [fixture](../../tool/windows/fixtures/windows-2025-cool-49860400268.csv)
contains **all 301 samples** of that pause from the `gc-windows-2025`
artifact, without IPs, tokens or process identifiers. To regenerate it,
use `control-results.json → phases.cool.samples` in order. Retain the
offset, rounded elapsed milliseconds, both cumulative CPU readings rounded
to microseconds, fixture payload bytes and the manager download counter.
For each row use the largest `cycle` in `gc-results.json → tun2socks`
whose log end offset does not exceed that worker's `trace_bytes`.

## Automated decisions

Run `python3 tool/windows/test_report_release_peaks.py` without any
adapter, driver or network access. The [tests](../../tool/windows/test_report_release_peaks.py)
replay the recorded event and change one condition at a time. They cover
an early timer wake, absent traffic evidence, a repeated or sustained
peak, the 50% boundary, 300% CPU, counter and PID changes, dropped
measurements, a short run and a one-byte delivery deficit.

The [workflow](../../.github/workflows/windows-release-hour.yml) runs the
replay first. A test-branch push whose subject starts with
`[windows-peak-replay]` requests only that replay and the local loopback
controls. It does not produce fresh hour results. Full runs also invoke
`python3 tool/windows/report_release_peaks.py path/to/hour-results.json`
and keep the output in `peaks.log`. The report checks original success,
delivery, phase lengths, PID continuity and CPU coverage. It computes
nearest-rank p99 on complete one-second and non-overlapping five-second
windows. It separately searches all rolling five-second windows for the
maximum. Elapsed time normalizes every CPU interval. A nominal one-second
interval outside (0.5, 1.5) seconds cannot qualify.

The [acceptance criteria](performance-acceptance.md) apply independently
to each scheduled load. A single high idle interval qualifies as
`observed` only with zero fixture bytes and at least one second's offered
volume (5,241,250 bytes) of traffic in the surrounding seven seconds.
This is a conservative reporting rule. No traffic is subtracted from CPU.
A loaded peak always remains visible for review. The checker raises a CI
warning for `review`, exits unsuccessfully for `block` or incomplete data,
and cannot certify continuous-stream pauses from scheduled batches alone.
An `ok` result only covers the checked scenario.

## Hourly measurements

[Four original hours](https://github.com/XIIIFOX/flutter_vless/actions/runs/49859679140)
at `da4548f4` used the optimized native manager with the five asset
hashes verified against the Release Example. The traffic is local TCP
through Wintun or SOCKS5. The tested rate was five responses of 1,048,250
bytes per second. Each group carried a distinct request ID per response.
All 72,000 bodies were checked in full, with no failed responses. No group
missed its one-second deadline. This measures application delivery over
TCP. It cannot determine IP packet losses, WAN latency or UDP delivery.

| Server | Mode | Mbit/s | Mean CPU | p99 1 s | Peak 1 s | Peak 5 s | Peak RSS MiB | Max response ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022 | VPN | 41.93 | 10.00% | 20.31% | 30.79% | 19.32% | 88.32 | 265 |
| 2025 | VPN | 41.93 | 15.30% | 25.00% | 32.81% | 22.50% | 92.17 | 515 |
| 2022 | SOCKS5 | 41.93 | 2.01% | 7.69% | 10.77% | 5.61% | 26.57 | 110 |
| 2025 | SOCKS5 | 41.93 | 1.25% | 6.25% | 9.38% | 4.38% | 27.20 | 47 |

Scope is the serving Xray plus tun2socks for VPN and Xray for SOCKS5.
Including the native manager gives means of 10.19%, 15.80%, 2.04%
and 1.73% in table order. Short-lived counter queries, the HTTP
fixture and Flutter UI are excluded. Three reads of the asynchronously
written status file were missing. All 14,400 one-second CPU intervals
and all payload outcomes were present. The [summary CSV](evidence/windows-hour-2026-12-16.csv)
also includes private bytes before, after and following two five-minute
pauses, each with the original processes still running.

After warm-up, median private memory between minutes 10–20 and 50–60
changed by +0.54, 0.00, +0.07 and −0.15 MiB in table order. The
control's second pause reduced tun2socks private memory by 14.67 MiB
and 13.70 MiB. Over that same pause the latest Go scavenger readings
showed 15.04 MiB and 13.70 MiB more returned to the OS. See the
[Go trace fields](https://pkg.go.dev/runtime@go1.23.1#hdr-Environment_Variables).
Delayed return of pages accounts for much of the apparent retention at
15 seconds. The manager process showed a smaller unexplained 0.86–1.24
MiB increase between the two warm windows with stable median thread
and handle counts. One hour cannot rule out a slower leak.
