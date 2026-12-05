# macOS HEV handoff and CPU investigation

The [cross-platform follow-up](vpn-forwarding-performance-regressions.md)
tracks the remaining forwarding and performance checks.

## Incident

On a physical Apple Silicon Mac, Example 128 lost inbound traffic about 5 minutes
28 seconds after starting. Example 130 reproduced it after 5 minutes 34 seconds
with the hardened HEV archive and MTU 4000. HEV returned code 0, the
`XrayTunnel` process stayed alive, and the OS still reported a connected VPN.
The interface saw no inbound bytes for the next 59 five-second intervals while
outbound bytes continued. There was no matching tunnel crash report, recorded
thermal warning or evidence of memory termination in that observation. The
first HEV stop trigger was not captured in the 128/130 logs.

The regression uses a strict packet-flow stub to exercise worker replacement
while the old bridge has a read request pending. The old implementation lost
the new generation's read after the old callback completed. The fix shares one
read gate across all bridge instances in a provider. The gate drops stale
packets and lets the replacement bridge receive the next fresh batch. The
provider logs requested and unexpected HEV exits with the worker generation.

## Apple Silicon verification

Example 131 used both the read gate and the same hardened HEV archive as 130.
The VPN provider also selected `GOGC=100` and a soft Go memory limit of 96 MiB.
The original mobile budget is `GOGC=10` and 30 MiB. Build 131 enabled its
desktop setting for the macOS packet tunnel with the candidate SDK and
`FLUTTER_VLESS_MACOS_DESKTOP_XRAY_POLICY=1`. Its app proxy path still used
the mobile setter. The [current desktop policy](vpn-forwarding-performance-regressions.md#desktop-sdk-response-to-a-growing-live-heap)
applies to the provider, proxy and server delay checks. GC appeared in the live 130 profile.
A separate loopback test with a 36 MiB live Go heap, equal rate and byte-exact
results demonstrated the CPU and RSS tradeoff of the new settings.

On 131, one stable provider process was observed for 21 minutes 51 seconds with
user video traffic. A requested HEV restart happened inside the same process.
One five-second observation showed `Connecting`, and the next was
`Connected` with increasing inbound bytes. There were no inbound-zero runs
of 15 seconds or longer and no reported interface errors. The test did not
measure end-to-end packet loss.

| Actual download range | Build | Five-second windows | Mean tunnel CPU | Peak tunnel CPU | Peak tunnel RSS |
| --- | --- | ---: | ---: | ---: | ---: |
| 25–44 Mbit/s | 130 | 7 | 200.3% | 229.9% | 86.4 MiB |
| 25–44 Mbit/s | 131 | 29 | 23.2% | 36.0% | 99.0 MiB |

CPU is relative to one logical core. In the 131 observation, the 73.45 Mbit/s
burst used 44.56% CPU. The full-session tunnel RSS was 89.17 MiB at the start,
89.53 MiB at the end and 108.77 MiB at peak. These are passive observations
with varying download demand.

## Late CPU recurrence on the same Apple Silicon process

The user reported a CPU spike after the initial observation. Roughly 42 minutes
after provider launch, the same 131 process transferred traffic with a peak of
430.6% of one logical core. In 24 two-second windows outside stack sampling
with CPU at least 300%, the mean was 389.1% and the mean download rate was
54.4 Mbit/s. The window at peak CPU received 59.9 Mbit/s with roughly 165 MiB
RSS. Both directions continued transferring data. Retained provider and
system logs around the incident contained no matching HEV exit, provider crash
or OS thermal warning.

Repeated samples during the broader episode showed Go GC work in
`runtime.gcDrain`, `runtime.scanObjectsSmall` and
`runtime.tryDeferToSpanScan`. The process RSS and stack traces cannot identify
the retained Go objects or distinguish retained heap growth from allocation
churn. In an independent VLESS/WS/TLS loopback at 41.94 Mbit/s, when the live
Go heap was roughly 132 MiB, the 96 MiB policy still recorded 316 GC cycles in
16 seconds. This is a soft Go runtime budget. A low-pressure benchmark and
the packet read gate each address only part of the observed behavior.

## Intel verification

The [native x86_64 Actions run](https://github.com/XIIIFOX/flutter_vless/actions/runs/47208937906)
builds the same Xray producer revision, Go settings, hardened HEV, Release
provider target and bridge tests. The loopback traffic uses the real HEV and
Xray behind the packet bridge, with MTU 4000, TCP MSS 1460 and 5 MiB/s nominal
(41.943 Mbit/s). A 1,200-second desktop-policy run is bracketed by 120-second
runs with the original Go policy on the same VM and the same Xray SDK.
Each TCP block is checked against its expected bytes. The SDK reports the
effective memory settings on start and restart. The job records CPU, RSS,
each throughput window, post-stop idle, restart, and exact IPv4, IPv6 and
FakeDNS UDP requests and replies. The bridge suite reproduces the pending-read
handoff independently of the loopback download. The
[previous Intel baseline](https://github.com/XIIIFOX/flutter_vless/actions/runs/46982276076)
compared stock and hardened HEV under the old Go policy.

The Intel candidate transferred exactly 6,291,456,000 bytes in 1,200.06
seconds at 41.9408 Mbit/s, plus 52,428,800 exact bytes after restart. All 120
load windows made progress. The two original-policy controls measured 61.95%
and 77.20% tunnel CPU. The candidate reached 68.36% mean, 71.07% in the final
minute and 114.83% in the highest 10-second window. These estimates subtract
the local client and origin fixture threads. Process CPU including them was
92.55% mean. RSS was 25.04–27.67 MiB during the candidate, with 27.90 MiB on
restart. The workflow failed its below-50% CPU gate. Data integrity, restart,
the 11 bridge regressions and four UDP checks passed.

The older Intel result at the same bit rate used an MSS of 3,960 bytes. This
one used 1,460 bytes and processed about 3,601 downstream packets per second
versus about 1,368 in the older run. CPU per packet was also higher, so these
runs cannot isolate the cause of the numerical difference. In the new
20-minute candidate, Go reported a small heap and only 49 GC trace records
across startup, load, idle and restart. The result differs from the
high-GC Vision reproduction.

The loopback fixture runs without an installed Network Extension. The
[signed hosted preflight](https://github.com/XIIIFOX/flutter_vless/actions/runs/47101186653)
is blocked by missing signing credentials in the
`macos-vpn-development` environment. Profile registration, OS permission
and an actual Intel Network Extension traffic test remain separate checks.

## GC regression by configuration

The pressure replay uses VLESS RAW REALITY Vision with independently verified
HTTPS inside the tunnel. It opens 16 connections per second and retains about
132 MiB of reachable Go heap through synthetic routing rules. A/B/A changes
only the soft memory budget at `GOGC=100`. Each 40-second trial verified exactly
200 MiB at 41.94–41.95 Mbit/s.

| Go memory budget | Client CPU | Collections in 40 seconds | Peak RSS |
| --- | ---: | ---: | ---: |
| 96 MiB | 84.03% | 1,230 | 289.03 MiB |
| 192 MiB | 5.53% | 3 | 299.39 MiB |
| 96 MiB, repeated | 85.18% | 1,253 | 276.11 MiB |

A second controlled test changed only the Vision TLS record parser. The
parser now scans five-byte headers across the existing buffers, with no
copy of the payload. Regression tests compare the old and new results on
complete, fragmented and malformed records and assert zero allocations in
the parser. The 16 KiB check dropped from 18,432 bytes to zero allocated per
call. Whole-client CPU differences were within the variation of the
unchanged control runs at either budget.

The desktop budget shipped in the 131 test build remains 96 MiB. The optional
runtime metrics API records the live heap, heap goal, Go-managed memory,
allocation totals, GC cycles, GC assist and marking CPU, and the last cycle
with GC limiting. It is built with `--runtime-metrics` and enabled in the
diagnostic macOS provider with `FLUTTER_VLESS_MACOS_DESKTOP_XRAY_METRICS=1`.
These counters can distinguish allocation churn from sustained live-heap
growth in a signed device run.

The [Intel GC configuration matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/47214412248)
checks REALITY Vision, WS/TLS, XHTTP H2/TLS, and a separate routing profile
with two round-robin VLESS nodes. It keeps payload and offered rate constant
and requires a matched measured rate, receipt in each time window, exact byte
counts and GC suppression with the experimental budget. Node-specific
payloads in the round-robin case prove that both peers handled their share.
CPU and RSS are recorded for every leg so they can be compared on the same
host. All traffic and certificates are synthetic and local.

On Apple Silicon, the 15-second matrix reproduced pressure in all four
configurations. Each leg verified 75 MiB. The candidate kept the measured
download at 41.93–41.94 Mbit/s.

| Profile | GC cycles, 96 MiB A/A | GC cycles, candidate 192 MiB | Candidate CPU |
| --- | ---: | ---: | ---: |
| REALITY Vision | 447 / 462 | 0 | 2.60% |
| WebSocket/TLS | 304 / 305 | 3 | 4.67% |
| XHTTP H2/TLS | 265 / 258 | 0 | 4.53% |
| Routing and round-robin | 299 / 293 | 3 | 5.20% |

The same matrix passed on native Intel. The cursor candidate transferred
41.59–41.92 Mbit/s across the four configurations. Each leg verified all
240 connections and 75 MiB. The round-robin candidate sent exactly
120 connections and 37.5 MiB through each peer. The two Intel 96 MiB
controls per profile recorded 100–203 GC cycles in 15 seconds, and all
four 192 MiB candidate legs recorded 1–4. This short standalone matrix
does not measure the Intel packet-bridge CPU target.

Eight additional five-second trials covered the same four configurations with
no synthetic domain pressure at both budgets. Each verified 25 MiB at
41.86–41.94 Mbit/s. Observed peak RSS across the short lean trials was
43.95–45.91 MiB.

A separate 600-second Apple Silicon Vision trial used the cursor client and
the 192 MiB budget with the same baseline server. It verified 3,145,728,000
bytes and all 9,600 connections at 41.9429 Mbit/s. Each five-second window
received payload. CPU was 3.97% overall and 2.80% in the final minute. RSS
peaked at 324.45 MiB with the synthetic domain set and ended at 179.56 MiB.
The instrumented, signed Network Extension still needs validation with this
experimental budget and at least the duration of the original live incident.

To reproduce the matrix on the test branch:

```sh
gh workflow run ci.yml --ref fr/macos-connected-progress-cpu \
  -f validation=macos-xray-gc-matrix -f apple_runner=macos-26-intel
```

## Other operating systems

A connected status can coexist with a stalled data path on any platform.
These paths use different handoff and recovery mechanisms.

| Platform | Code path | Coverage needed for the same symptom |
| --- | --- | --- |
| iOS | The provider gives HEV a `utun` file descriptor and checks HEV plus managed SOCKS readiness. The Swift packet callback gate is specific to macOS. iOS retains its mobile Go memory budget. | On an iPhone, run timestamped TCP/UDP traffic across a short DNS TTL or endpoint change. Verify bytes on the intended tunnel, worker replacement, extension RSS and time to resume delivery. |
| Android | `VpnService` passes the TUN descriptor to a separate tun2socks child and waits for the previous child to stop. The periodic packet-path check uses the app's routed traffic when the app is captured. | Keep Xray and tun2socks alive while stalling the test data path. Check status and exact transfer recovery, including configurations that exclude the host application from capture. |
| Windows | Wintun and Xray run in separate processes. The watchdog checks process and adapter state and probes an IPv4 TCP path. | Reproduce an alive-but-stalled worker while route protection remains active. Exercise IPv6 and UDP/QUIC separately from the watchdog's IPv4 TCP path. |

A macOS result establishes neither traffic continuity nor a CPU target for
these platforms. The Vision parser is shared by Xray builds that use that transport.
Evaluate CPU and RSS independently of the forwarding check.
