# Android Release Example · one hour of TCP and port reuse

> Historical test from 17 December with the earlier Core and updated
> worker. See the [integration record](integration-1.1.8-2.md) for results
> with the distributed protect3 component.

17 December 2026, 13:16:31–14:16:32 MSK. The [ordinary Release APK](android-release-tcp-reuse.md)
from the Android fix in `b07c2e31` completed the WebSocket TLS hour.
The CPU mean and p99 met the [targets](performance-acceptance.md).
One high sample remains unexplained. This is a result for one emulator
and one local route. Public Android delivery and the combined release
remain open.

## What ran

* Android 15 API 35 ARM64 on a fresh Pixel 6 emulator. Example 1.1.8+123
  in VPN mode, local signing key, Release entry point, Xray 26.11.9-protect1
  and the fixed tun2socks. The installed base APK SHA-256 was
  `ab7452faccb532c6c2fa23e4203f1a254c65fab1c25e00cb50ab6a0a5ff66afa`.
  Only the external probe and server changed for this test.
* [Reproduction steps](../../tool/fixtures/tcp_tuple_reuse/release/README.md#one-hour-tcp-test).
  A client bound to the Example TUN reached a pinned TLS origin through
  the local VLESS peer. The controlled sender issued five indexed 1 MiB
  blocks per second. The 10 s preflight delivered 50 MiB at 41.719 Mbit/s.
  It missed the timing target and is excluded from the hour.
* One uninterrupted download delivered 18,874,368,000 bytes in
  3,600.079651 s, **41.942112 Mbit/s** through the last verified byte.
  The client checked all 18,000 block numbers and payloads, then EOF.
  There were no missing, reordered, duplicate or corrupted application
  blocks. The measurement does not count IP drops or TCP retransmissions.
* Starting in minute 3 and every five minutes afterwards, the client
  scheduled three 20-second waves at 10 connections/s. Each wave used
  180 new ports and reused 20 after about 10 seconds. The client verified
  that the first socket closed before each reuse. The server validated
  5,120 request bytes per ID. The client checked the response ID, token,
  8,192 bytes and EOF. All 6,480 fresh and 720 repeated requests completed
  within the download window. No timeout or bind failure occurred.
  The slowest reused TCP connect took 11 ms, excluding TLS and the body.

## CPU

Percentages are relative to one logical CPU. Each row uses process times
over the same guest uptime intervals. The extended total adds the Android
VPN daemon and its reaped children to the two persistent workers.
The daemon starts a short-lived [Xray stats command](../../packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/flutter_vless/xray/core/XrayCoreManager.kt)
to read traffic. Linux accounts child time on collection, so its exact
distribution within a short interval is approximate. Both totals exclude
the UI, external traffic generator and host.

| Scope | Nominal window | Complete intervals | Mean | p99 | Peak | ≥50% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Xray + tun2socks | 1 s | 3,599 | 9.15% | 18.00% | 53.47% | 1 |
| With daemon and children | 1 s | 3,599 | 10.20% | 20.00% | 59.41% | 1 |
| Xray + tun2socks | 5 s | 719 | 9.15% | 16.37% | 34.65% | 0 |
| With daemon and children | 5 s | 719 | 10.20% | 18.16% | 38.02% | 0 |

Sample widths were 0.99–1.41 s. The sampler checked PID, parent and
start time, using 100 clock ticks/s and 4,096-byte pages. Only intervals
fully inside transfer count. Nearest-rank p99 uses non-overlapping
windows. Four remaining intervals count in the one-second series.
The highest sliding five-interval values also matched the table peaks.
Mean CPU split was 4.55% Xray, 4.60% tun2socks, 0.10% daemon and 0.94%
exited children. The UI averaged 0.22% separately.

## Two events to retain

* At 20:54.026, the 1.01 s peak split into 27.72% Xray and 25.74%
  tun2socks before rounding. Five full blocks arrived in this interval.
  The preceding and following intervals measured 36.00% and 39.22%,
  followed by 11%. RSS held at 139.125 MiB. No short wave was running.
  A fixed 4 MiB SHA-256 task on the host took about 2.09 ms during the
  interval versus a 1.48 ms median. Three seconds earlier it took
  5.07 ms. These observations cannot establish a host, GC or library cause.
* The longest delivery gap was **734.872 ms** before block 6,122 at
  20:25.024. That block's sender woke 5.175 ms late and completed the
  local write in 0.883 ms. The guest sampler also had its widest interval
  (1.41 s) around the gap. A scheduling delay is plausible. This does
  not isolate the affected component. No gap reached one second.

## Resident memory

Simultaneous RSS in MiB for the two persistent workers, sampled once
per second. The totals may include shared pages twice.

| Window | Median Xray | Median tun2socks | Median total | Peak total |
| --- | ---: | ---: | ---: | ---: |
| Idle after preflight, 13 samples | 54.75 | 33.25 | 88.00 | 88.88 |
| First 5 min | 63.50 | 65.06 | 128.56 | 136.00 |
| Minutes 10–20 | 65.13 | 73.75 | 138.88 | 139.13 |
| Minutes 50–60 | 65.63 | 73.75 | 139.38 | 139.50 |
| Quiet period, 3–178 s after transfer | 65.75 | 73.75 | 139.50 | 139.50 |

Most of the increase happened early in tun2socks. Median RSS rose
0.50 MiB between the two warm ten-minute windows. The last three
minutes without traffic kept the VPN connected. Worker CPU averaged
0.075% during seconds 3–178 and RSS stayed at 139.50 MiB. No worker
swap was observed. The UI and daemon medians under load were 179.84
and 94.12 MiB separately. The traces show a plateau, with no evidence
of sustained growth at the initial rate. This build exposes no Go heap,
GC trace or session census. RSS alone cannot distinguish cached pages
from live objects or rule out a slower leak.

## New connections after idle

A separate fresh request after 180 s of idle passed. Three more one-off
requests passed. TCP connect took 0–1 ms. Time from exchange start through
TLS took 1,069–1,290 ms. A subsequent standalone wave passed 200/200
with a median of 302.5 ms through TLS. The corresponding hourly median
was 54 ms, p99 158 ms, maximum 405 ms.

In a further 200/200 control, 91 handshakes completed during a 10 s
download with a 68 ms median. For 99 requests started at least one
second after the final block, the median rose to 289 ms. The short
download passed all 50 MiB and missed its own timing threshold at
41.696 Mbit/s. These post-hour controls are excluded from the hour.
The previous standalone WebSocket run also showed slower TLS setup.
Check the idle-to-active transition on hardware and with an independent
control before assigning it to the emulator, server or library.

## Evidence and release work

* [Five-minute windows](evidence/android-hour-windows-2026-12-17.csv)
  include the quiet second minute of each cycle under continuous load.
  [All 36 TCP waves](evidence/android-hour-waves-2026-12-17.csv) include
  actual start offsets, completion, CPU and RSS. Whole-hour statistics
  use all complete intervals, including those across window boundaries.
* Android still needs a new published AAR with all four verified workers,
  updated wrapper pins, a clean consumer, sustained UDP and on-device
  checks. Repeat the hour for Reality Vision and XHTTP on the candidate.
  [The other platforms](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/release-review-2026-12-16.md) require a shared
  candidate including the Apple queue correction, verification on a signed
  iPhone and both Mac architectures, and Windows IPv6 UDP retesting.
* The test branch's `tool/test_runtime_version_pins.py` passed 15/17 tests.
  The Android changelog starts with `Unreleased` while the package still
  says 1.1.8. The Windows ZIP check also counts an independent EXE digest.
  Verify both artifacts separately. PR #32 at `f5ed9874` uses different
  runtime inputs. Align the platform versions, root minimums, changelogs
  and consumer checks before release.
