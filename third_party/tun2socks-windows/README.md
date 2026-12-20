# Windows UDP read comparison

This producer is for a controlled comparison in Actions. It builds two
Windows x64 versions of the standalone tun2socks worker. It never installs
a driver, starts the VPN, replaces a released binary or publishes a package.

## Change under test

The Example worker reports Go 1.23.1 and upstream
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

## Reproduce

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
`recovery_transport=default` for the two experimental modes.

| udp_worker | udp_seconds | What runs on each Server version |
|---|---:|---|
| published | 3600 | Shipped tun2socks on two hosts with 2 and 8 MiB test receivers |
| pair | 180 | Control, candidate, candidate, control on one host with a 2 MiB receiver |
| candidate | 3600 | Patched tun2socks on two hosts with 2 and 8 MiB test receivers |

Use the paired sessions for same-host comparisons. Each session starts
a new VPN, checks the running images and must clean up before the next
session. The long jobs check sustained behavior on different hosts.
Compare their delivery results directly, but avoid attributing differences
in absolute CPU to one code change. The release installer, routine Example
builds and public artifacts continue to use the published worker.

After extracting a measurement artifact, replay the receipt offline with
`python -B tool/windows/report_udp_events.py path/to/udp-r2-results.json`.
The [measurement notes](../../doc/release/windows-release-ipv6-udp.md)
explain the counter boundaries and the limits of the comparison.
