# VPN forwarding and CPU regression checks

The [macOS investigation](macos-hev-forwarding-and-cpu.md) records the
reproductions and measured results through the start of this follow-up.
Preserved source and reports can be recovered from test-branch checkpoint
`588fdd3cd7b578fab7ac24c1e88cccbc68e918d1`.

[Machine-readable baselines](evidence/vpn-performance-2026-12-04.json) preserve the comparable counters.

## Symptoms and baseline

| Observed case | Baseline evidence |
| --- | --- |
| macOS 128/130, connected with no inbound data | HEV exited with code 0 after about 5½ minutes. The provider survived. The inbound counter stopped advancing for at least 295 seconds while the interface still sent packets. The unit test reproduced a pending read belonging to the old bridge. |
| macOS 131, HEV replacement | On Apple Silicon the provider and interface survived a requested HEV restart. Inbound bytes increased by the next five-second observation. |
| macOS 131, late CPU spike with traffic | The same live provider reached 430.6% of one logical core after about 42 minutes. CPU averaged 389.1% over 48 unprofiled seconds at or above 300%. Both directions progressed. Go GC dominated the sampled computational stack frames. RSS is whole-process memory, so the exact live Go heap at the time remains unknown. |
| macOS Intel at 1,460-byte MSS | At 41.94 Mbit/s the 20-minute loopback delivered 6,291,456,000 exact bytes. Tunnel CPU averaged 68.36%, and RSS ended at 27.67 MiB. The small Go heap and few GC records point to a separate packet-path investigation. |
| Controlled Vision GC pressure | Same 41.94 Mbit/s and about 132 MiB reachable Go heap. At 96 MiB the client used 84–85% CPU and collected 1,230–1,253 times per 40 seconds. At 192 MiB it used 5.53% CPU and collected three times. The desktop experiment has a memory tradeoff and does not qualify iPhone memory settings. |

The initial configuration matrix covered REALITY Vision, WS/TLS, XHTTP H2/TLS,
and routing through two round-robin peers with distinct byte receipts.
The matrix passed on [native Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/47214412248)
and Apple Silicon. The Vision parser regression checks fragmented and
malformed records and prevents a temporary full payload copy. The effect of
that copy in full-client CPU remained inside the spread of matched reference
runs.

## Follow-up verification

| Platform | Check under traffic | Failure or transition to cover |
| --- | --- | --- |
| macOS Apple Silicon | Observe the signed Example longer than the previous time to failure. Record Go heap, allocation and GC progress next to process CPU/RSS and interface bytes. Use same-profile short and long runs for a candidate. | HEV replacement on the same provider, prolonged zero inbound with outbound traffic, and a late CPU spike while packets continue flowing. |
| macOS Intel | Run both bridges in one hosted VM at matching bit rate, MSS, HEV and Xray policy. Record packets per second, whole-process and fixture-excluded CPU, RSS, exact bytes and restart. | The previous loopback exceeded the CPU target despite passing byte integrity. Signed Network Extension validation requires provisioning for the hosted runner. |
| iPhone | Use an owned signed test configuration with diagnostics, then validate the handset for sustained traffic and memory. Retain the mobile memory budget until there is device evidence for a change. | HEV uses a direct `utun` descriptor on iOS. Check end-to-end forwarding after worker replacement even when local HEV and SOCKS readiness pass. |
| Android | Test in an owned emulator at matched traffic and poll deadlines. Measure the independent native workers and health checks under load. | An alive tun2socks worker can stop making progress. Verify a monotonic health deadline and a protected data-path recovery. |
| Windows | Run the owned workers and Wintun at fixed speed in Actions, recording process CPU, RSS, private bytes, handles and threads. | Keep test workers alive while suspending forwarding. Check readiness, WFP retention, replacement worker identity and exact data after recovery. Include IPv6 and UDP coverage alongside the periodic IPv4 TCP probe. |

Tests should report time and per-core CPU, resident memory and the maximum
observed values, exact payload, transfer rate, progress per window, and
recovery latency where applicable. A build or loopback test qualifies the
paths it runs. The installed VPN and a representative sustained workload
remain separate acceptance checks where the platform requires installation
or consent.

## Confirmed mobile findings

On the owned Android API 35 arm64 emulator, suspending the test tun2socks
child kept the PID alive and stopped forwarding while VPN capture persisted.
The previous periodic check counted completed telemetry ticks, making its
deadline drift when a statistics command took longer. After moving the check
to a monotonic interval, recovery reached the child but did not replace it.
Android's default graceful signal used by this Process implementation did not
reap a stopped child. The fixed service checks the launch identity and sends a
bounded forced signal only to its owned worker after graceful shutdown times
out. The test received its exact marker again in 42.0 seconds and confirmed
capture throughout the recovery. The baseline remained stalled at the test's
51.7-second limit. A separate guest sample measured roughly 8 ms CPU per
statistics subprocess on a quiet emulator.

The same emulator reproduced a separate stuck Xray process. The old VPN
could not reap the stopped-but-live Core and never resumed delivery in the
test window. The ordinary VPN launcher now uses the same process-identity
receipt and bounded reap for both children. The new Core restored the exact
test response in 38.106 seconds with capture preserved. The re-run for
paused tun2socks recovered in 38.916 seconds. Quick Start and proxy-only keep
their existing launch path. The device run used the published Android
runtime and covered the standard VPN path.

A separate fixed-rate Android stream verified 2,936,012,800 bytes and passed
18 pairs of private and routed health checks, then stopped at 9 minutes 24
seconds. The private read got EOF before the owned listener accepted it.
Android recovered to a new generation and the active stream was interrupted.
Observed peak CPU was 2.77% for Xray and 5.35% for tun2socks on measured windows.
The temporary process monitor had a gap, and the tunnel showed no signs of
sustained CPU escalation in the recorded windows. A subsequent 60-second
test checked all 314,572,800 bytes with the same worker generation. The
readiness failure mode is recorded separately from the fixed paused-worker
case and remains under investigation.

iOS provider diagnostics rewrote the whole bounded App Group log after every
message. A regression now verifies immediate in-memory visibility, burst
coalescing, shutdown flush behavior and stale scheduled-write invalidation.
The host Swift suite covered 330 tests with one pre-existing skip. The
instrumented 30 MiB policy comparison on a standalone ARM client measured
fewer GC cycles for lean Vision and a small WS profile after increasing GOGC.
Near or beyond the 30 MiB budget, XHTTP and round robin still collected
frequently. The iPhone candidate retains the existing Go policy.

## Diagnostic builds

macOS Example 132 was signed separately. Its VPN provider uses the test-only
192 MiB budget and exposes runtime metrics at the existing traffic-log
cadence. Its proxy path continues to use the original 30 MiB policy. The
installed Example remained on build 131 while testing on isolated fixtures.

iPhone Example 135 was signed for the attached test phone. The diagnostic
provider records cumulative CPU, physical footprint, generation, forwarding
state and byte counters at five-second intervals. The measurement requires a
user-approved device session and uses the existing 30 MiB Go policy.

## Native Windows configuration matrix

All 16 legs on Windows x64 transferred 75 MiB and completed 240 connections
per leg at 41.9408–41.9428 Mbit/s. The round-robin profile verified 120
connections through each peer. The controlled heap remained around 131–133
MiB. At a forced 96 MiB budget, Xray averaged 164–202% of one core with 352–432
collections per 15-second leg. At 192 MiB, the cursor candidate used 7.50–9.06%
CPU with two or three collections and peak RSS of 203.4–204.4 MiB. The
96 MiB reference peak RSS was roughly 165–186 MiB. The stock and cursor
binaries at the same budget had mixed CPU differences. These are explicit
fixture budgets. The regular Windows VPN launches its own Xray process
without the macOS provider's memory setter.

## Windows Wintun worker recovery

The live Windows fixture delivered 314,572,800 exact bytes in each of three
60-second load phases. Between phases it deliberately suspended one owned
worker. The same manager PID retained WFP protection throughout both recoveries.
Each recovery replaced both worker PIDs and delivered a new exact 1 MiB response.

| Phase | Throughput, Mbit/s | Xray mean / peak CPU | Tun2socks mean / peak CPU | Combined peak RSS |
| --- | ---: | ---: | ---: | ---: |
| First connection | 41.93 | 1.87% / 4.69% | 8.85% / 10.94% | 83.33 MiB |
| Connected after a tun2socks stall | 41.94 | 1.48% / 2.50% | 8.15% / 10.62% | 83.86 MiB |
| Connected after an Xray stall | 41.94 | 1.93% / 5.94% | 8.46% / 10.94% | 84.68 MiB |
| Final 15-second load | 41.94 | 2.29% | 7.19% | 76.98 MiB |

After suspending tun2socks, the first test transfer failed after 516 ms, the
status reported unavailable after 2.328 seconds, and a new exact transfer
arrived after 5.359 seconds. The corresponding Xray durations were 515 ms,
5.922 seconds and 7.984 seconds. The intentional stalls interrupted their test
flows. Scheduled load phases completed in full. CPU samples cover the two
persistent workers. The check verified cleanup of owned workers and WFP filters.

## Long Windows Wintun observation

During the first 15 minutes at 41.94 Mbit/s, the published-runtime profile
verified 4,718,592,000 bytes. Xray used 2.66% mean CPU and reached 30.18 MiB
RSS. Tun2socks used 13.64% mean CPU and reached 56.35 MiB RSS. The candidate
progressed to 6,768,558,080 exact bytes before one HTTP body stalled with a
five-second read timeout, around 21 minutes 31 seconds into loading. The
request had already received valid headers and the origin token. The last
resource samples retained both worker PIDs, and the runtime continuously
reported Running through the observed segment. This run ended before the
planned worker-suspension cases. The scope of the stall remains open.

## Runs

- [Intel packet bridge at fixed MSS](https://github.com/XIIIFOX/flutter_vless/actions/runs/47322200141)
- [Windows 45-minute load and recovery](https://github.com/XIIIFOX/flutter_vless/actions/runs/47319065070)
- [Apple Silicon 45-minute Vision pressure replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47319456149)
- [Windows native Xray configuration matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/47319682987)
- [Windows worker-stall regression](https://github.com/XIIIFOX/flutter_vless/actions/runs/47324005299)
- [Windows 45-minute rerun with correlated flow receipts](https://github.com/XIIIFOX/flutter_vless/actions/runs/47324042862)
- [Proxy routes and four balancing strategies on Windows and Apple Silicon](https://github.com/XIIIFOX/flutter_vless/actions/runs/47325535691)
