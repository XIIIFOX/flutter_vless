# Windows tun2socks build and UDP comparison

The source checkout includes a Windows x64 VPN helper. The production
candidate, the instrumented copies and the read comparison use separate
producers. Running them does not install a driver, start a VPN or publish a
package. The released Xray executable and Wintun DLL stay pinned.

## TCP recovery under mixed load

The overlay follows [RFC 8985 section 7.2](https://www.rfc-editor.org/rfc/rfc8985.html#section-7.2)
for segments sent on the same clock tick. Compare the segment end with
the end of the last delivered segment using TCP sequence arithmetic. Seed
the latter from the initial sequence so tick zero also works across wrap.
The inverted comparison could mark newer data lost and consume the shared
Wintun ring with retransmissions.

The producer first reproduces five failures on the pinned source, then
requires all eight ordering controls to pass. Two in-memory TCP transfers
check each byte of a 7.5 MB payload, with native and coarse clocks. The
test reserves space for 1.45 seconds of concurrent UDP and checks the TCP
byte budget and retransmissions. Only a separate Windows mixed run measures
how NDIS actually releases packets and whether UDP arrives on time.

## Rebuild the helper used by setup

Use Python 3.11+ and Go 1.27.5. Run from the repository root with a fresh
output directory. The [producer](pressure.py) uses verified upstream Go
modules, an isolated vendor tree and overlays. The diagnostic markers in
[trace.py](trace.py) are absent from this build.

```sh
python -B third_party/tun2socks-windows/pressure.py --output build/tun-guard \
  --verify-bundle lib/src/setup/windows/tun2socks-windows-amd64.zip
```

The output includes the executable, the corresponding upstream notices,
a ZIP and a manifest of input revisions and output hashes. Verification
compares both uncompressed files byte for byte with the setup archive.
[Windows setup](../../lib/src/setup/windows.dart) separately checks the
archive, both member digests and the PE architecture. The package URI
resolves from the dependency. Only a managed x64 VPN can select this file.
Setup accepts the exact hashes of the published helper and the earlier
8 MiB test build for migration. It rechecks the inspected image before
replacement and preserves custom runtimes. The [package allowlist](../../.pubignore) keeps this
specific archive in future packages. This checkout does not change any
previously published version.

The helper includes the read change below. It also handles pressure on
the 16 MiB Wintun send ring. The session size sets both rings, adding
16 MiB of total ring capacity compared with the previous 8 MiB setting.
This gives UDP room to advance when one TCP reader is stalled and a
second download consumes space on the shared adapter. It does not impose
a bandwidth limit or guarantee space for arbitrary bursts.

[The retry](wait.go.in) applies only to
`ERROR_BUFFER_OVERFLOW` before an allocation succeeds. The writer
sleeps between attempts, checks shutdown and tries once after the final
wake. The first refusal starts one 650 ms budget. A small TCP ACK can
fit while the next UDP datagram is still blocked. Sharing the deadline
prevents that ACK from granting another 650 ms. Rearming requires at least
1,280 bytes of successful progress (the [IPv6 minimum MTU](https://www.rfc-editor.org/rfc/rfc8200.html#section-5)).
A larger blocked frame raises the remaining requirement to its own size.
After expiry each write still attempts allocation once. The native writer
reports an error if that attempt fails. Close signals the reader and
waits for active session users before ending the session.

The gVisor outbound channel holds up to 4,096 packet references, up from
1,024. The extra slots cost 24 KiB on x64 plus any queued packet storage.
At 4,096 datagrams/s a 650 ms stall represents about 2,663 packets. Other
traffic, scheduling delays and a full channel can still exceed these
limits. This change provides bounded buffering. UDP delivery remains
best effort. [Tests with a controlled clock and session](wait_test.go.in)
exercise the actual overlaid write and close methods, including timeout,
recovery and partial writes. They also reproduce the original silent drop.

## Isolating the SOCKS read change

The previously shipped worker reports Go 1.23.1 and upstream
[commit 4127937e](https://github.com/xjasonlyu/tun2socks/tree/4127937ea7c450a5230b273f406c9410acec2be7)
(v2.6.0). The [UDP pump](https://github.com/xjasonlyu/tun2socks/blob/4127937ea7c450a5230b273f406c9410acec2be7/tunnel/udp.go#L69)
provides a reusable 65,535-byte slice. After receiving a datagram of
length `n`, the [SOCKS reader](https://github.com/xjasonlyu/tun2socks/blob/4127937ea7c450a5230b273f406c9410acec2be7/proxy/socks5.go#L169-L188)
passes the whole slice to the [decoder](https://github.com/xjasonlyu/tun2socks/blob/4127937ea7c450a5230b273f406c9410acec2be7/transport/socks5/socks5.go#L370).
The resulting payload slice extends to the end of that buffer. The
overlapping copy includes the unused tail even though the length returned
to the caller already accounts for the received size.

For a 1,280-byte payload with a 22-byte IPv6 SOCKS header, the copy covers
65,513 bytes in the original implementation. The candidate decodes
`b[:n]` and returns the decoded payload length. It copies 1,280 bytes.
The difference at 4,096 packets/s is 250.91 MiB/s of logical copy length.
It does not measure memory bus traffic, resident memory or tunnel CPU.
The socket buffers, queue policy and Wintun path stay unchanged.

The same full-buffer call is present in
[v2.7.0](https://github.com/xjasonlyu/tun2socks/blob/8dda19e8e4613e014f0b12f3e624fdff5e5f23b3/proxy/socks5/socks5.go#L170-L190)
and the [14 December source](https://github.com/xjasonlyu/tun2socks/blob/0031bdbd3c003a5af33cff1c627de60355189834/proxy/socks5/socks5.go#L170-L190).
The experiment only changes the pinned v2.6.0 reader.

### Reproduce the read comparison

Use Python 3.11+ and put the Go 1.23.1 compiler in PATH. This older
toolchain matches the shipped worker solely for the experiment. Consult
[Go release history](https://go.dev/doc/devel/release) before selecting a
production toolchain. Choose a new output directory.

```sh
python -B third_party/tun2socks-windows/build.py --output build/tun-udp-pair
```

[build.py](build.py) downloads the pinned module and its dependencies
into a disposable module cache using the public Go proxy. For an offline
replay, set `GOPROXY` to a single local file URI pointing to a populated
module download directory. The producer checks the module and go.mod
sums and hashes the two dependency files, SOCKS reader, decoder, UDP
pump and buffer size definition. It builds a separate source copy with
a one-file [Go overlay](https://pkg.go.dev/cmd/go#hdr-Compile_packages_and_dependencies)
on the candidate only. No package cache file is edited in place.

The [tests](udp_read_test.go.in) use a synthetic datagram source and the
real reader. The control must fail on an overwritten tail after returning
a correct IPv6 payload. The candidate must preserve the tail, UDP address
and bytes across alternating sizes, reject incomplete headers and preserve
the underlying receive error. The host then runs the in-memory benchmark
in control, candidate, candidate, control order twice. Interpret nanoseconds
per call and allocations on that host separately from live VPN measurements.

The output includes `control/tun2socks.exe`, `candidate/tun2socks.exe` and
`manifest.json`. Both builds disable cgo and VCS stamping, use the same
compiler flags and report their own SHA-256 digests. The control uses the
upstream source. Its build metadata differs from the distributed Example
worker. Require the selected executable and running child to match the
corresponding manifest digest during the experiment. Keep the published
worker hash checks unchanged for release tests.

## Run on a disposable Windows VM

The [Windows workflow](../../.github/workflows/windows-runtime.yml)
requires `validation=ipv6-udp`, `runtime_source=published`,
`udp_reader=native` and `udp_schedule=sweep`. Keep
`recovery_transport=default` for diagnostic workers. With `udp_worker=guard`,
select `recovery_transport=direct` to add an independent VM for two
protected worker interruptions. Each new pair of running executables
must match the selected hashes.

| udp_worker | udp_seconds | What runs on each Server version |
|---|---:|---|
| published | 3600 | Shipped tun2socks on two hosts with 2 and 8 MiB test receivers |
| pair | 180 | Control, candidate, candidate, control on one host with a 2 MiB receiver |
| candidate | 3600 | Patched tun2socks on two hosts with 2 and 8 MiB test receivers |
| trace | 180 or 720 | Diagnostic workers with 8 and 1 MiB rings, fixed 2 MiB receivers |
| guard | 180 or 3600 | Uninstrumented helper built from the overlays, 2 and 8 MiB receivers |

Use `udp_scenario=steady` for ordinary load. A separate
`udp_scenario=delayed-peer` trial interleaves delayed TCP and UDP reads
while the original UDP flow continues. The trace pilot runs one 180 s
cycle. The helper also supports a full hour with twenty such cycles.

Use `udp_worker=guard` and `udp_scenario=mixed` to repeat the same
plan with an independent 7,500,000-byte TCP transfer during each 1,703,
1,766 and 2,100 ms TCP hold. This adds three bursts per 180 seconds,
or 60 per hour. The [fixture](../../tool/windows/udp_side_flow.py) checks
every byte, requires progress before the slow read and records how much
was verified at that point. The UDP delivery, speed, gap and CPU checks
are unchanged. Both TCP connections use the same Wintun adapter.

`udp_worker=trace`, `udp_scenario=deadline-probe` and `udp_seconds=180`
select a [separate diagnostic](probe.py) built with Go 1.27.5. It
combines the production changes with a 1 MiB ring, timed retry counters
and controlled TCP and UDP reads. The [recovery check](../../tool/windows/trace_udp_path.py)
requires an observed allocation failure after the wait budget, exact
matching failed and missing IDs, a later successful retry, the same
association and 30 s at the target rate. A successful recovery job still
records a failed delivery test. Never include these packets in an
ordinary release verdict.

Use the paired sessions for same-host comparisons. Each session starts
a new VPN, checks the running images and must clean up before the next
session. The long jobs check sustained behavior on different hosts.
Compare their delivery results directly, but avoid attributing differences
in absolute CPU to one code change. The guard job builds Example through
ordinary setup and checks both staged and installed bytes. The published
control omits this archive to reproduce the previous public installer.

After extracting a measurement artifact, replay the receipt offline with
`python -B tool/windows/report_udp_events.py path/to/udp-r2-results.json`.
The [measurement notes](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/windows-udp-native.md)
explain the counter boundaries and the limits of the comparison.
At `423a826d` with Xray 26.11.9-r2, the 16 MiB rings passed all four
steady hours. The [mixed workload](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/windows-udp-native.md#mixed-traffic-with-16-mib-wintun-rings)
interrupted three runs and lost 282,633 datagrams on the fourth.
Repeat both workloads when qualifying another Core or helper.
