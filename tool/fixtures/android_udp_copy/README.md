# Android UDP receive copy experiment

The pinned [tun2socks reader](https://github.com/xjasonlyu/tun2socks/blob/57550350c847c469aaa26a4748f4e51b6629ee7b/proxy/socks5.go#L169-L188) passes the whole receive slice to the [SOCKS decoder](https://github.com/xjasonlyu/tun2socks/blob/57550350c847c469aaa26a4748f4e51b6629ee7b/transport/socks5/socks5.go#L369-L408).
The [relay](https://github.com/xjasonlyu/tun2socks/blob/57550350c847c469aaa26a4748f4e51b6629ee7b/tunnel/udp.go#L68-L76) supplies a [65,535-byte buffer](https://github.com/xjasonlyu/tun2socks/blob/57550350c847c469aaa26a4748f4e51b6629ee7b/buffer/pool.go#L8-L11).
The decoder returns a slice through the end of its input. The original copy therefore moves 65,525 bytes for an IPv4 address or 65,513 for IPv6 even when the payload is 1,280 bytes.

The one-line [experimental diff](received-length.patch) restricts the decoder input to the `n` bytes received, including the SOCKS header. Only the payload moves. At 4,096 IPv6 packets/s the logical copy volume falls from 255.91 MiB/s to 5 MiB/s. Cache and memory-bus traffic can differ from these calculated volumes.

## Offline use

Run from the repository root with Git, Python 3 and Go 1.25 or newer. The first command is a standalone model for the two valid numeric address formats. Use the second command to measure the actual pinned reader.

```sh
python3 tool/fixtures/android_udp_copy/run.py --check-only
python3 tool/fixtures/android_udp_copy/run.py --source build/dec15-device/tun2socks-57550350c847
```

The source path may instead point at another local checkout of [commit 57550350c847](https://github.com/xjasonlyu/tun2socks/tree/57550350c847c469aaa26a4748f4e51b6629ee7b) from 20 November 2025. The runner verifies all three file hashes in the [pin manifest](../../../third_party/tun2socks-native/pin-manifest.json). It applies a zero-context diff to a temporary copy and checks that the only edit is the new slice bound. It compiles the original and modified readers side by side with the pinned address and decoder functions. A memory-backed packet reader supplies valid frames. All Go dependencies are standard-library packages. The runner disables module downloads and leaves the input files intact.

The tests cover IPv4 and IPv6 with empty and one-byte payloads, 1,280-byte payloads, the respective IP/UDP payload sizes for MTUs 1,500 and 4,000, and a complete 8,192-byte SOCKS frame. They compare payload, length, address and port and verify that the candidate preserves every byte beyond the received frame. The original must alter the tail in this fixture, ensuring that the control reproduces the excess copy. These sizes exercise the decoder alone. End-to-end delivery and fragmentation require separate checks.

To compile the test for Android without launching it, set `ANDROID_NDK_HOME` to NDK 28.2.13676358 or use the default macOS SDK location.

```sh
python3 tool/fixtures/android_udp_copy/run.py --source build/dec15-device/tun2socks-57550350c847 --android-build-check --check-only
```

The Android check uses the [build script](../../../packages/flutter_vless_android/android/build_tun2socks.sh) conventions for x86_64 and arm64-v8a with CGO, [NDK API 21 compilers](https://developer.android.com/ndk/guides/other_build_systems), PIE, external linking and 16 KiB page alignment. Temporary executables are removed. Tests execute on the host.

## Local measurements, 15 December 2026

Apple M5, Darwin arm64, Go 1.26.3, one logical processor, 1,280-byte payloads. Each [Go benchmark](https://go.dev/blog/testing-b-loop) uses three measurements per phase in original, bounded, bounded, original order. Values are median ns/op over six observations per variant. Both tested the pinned reader. The first run used a Go 1.24 language directive. The final harness uses 1.25 to match the pin.

| Run | Address | Original | Bounded | Allocations per operation, both variants |
| --- | --- | ---: | ---: | --- |
| First | IPv4 | 1,000.80 | 58.05 | 2, 52 B |
| First | IPv6 | 700.90 | 61.61 | 2, 64 B |
| Final | IPv4 | 640.80 | 44.52 | 2, 52 B |
| Final | IPv6 | 647.40 | 47.95 | 2, 64 B |

The local Android x86_64 tun2socks library matches the [published worker hash](../../../doc/release/evidence/macos-spike-2026-12-15/android-published-runtime.json). Its metadata records Go 1.25.4 and a modified working tree at the pinned revision. The test isolates one UDP receive operation. It omits syscall, scheduling, TCP, VPN and radio costs. The final median differences at 4,096 calls per second amount to roughly 2.45 ms of host time per second. No Android CPU reduction or resolution of the TCP spike follows from that estimate. An Android comparison needs two builds with the same local changes, compiler and flags, differing only in this slice bound.

## ARM64 emulator, API 35

The [ARM64 emulator test](../../../doc/release/evidence/device-ab-2026-12-15/android-arm64-copy.txt) used Go 1.26.3, NDK 28.2, a disposable Pixel 6 image and the same ABBA order. The original and candidate reader each passed all size checks. IPv4 medians were 806.25 and 50.92 ns per operation, IPv6 medians 797.70 and 58.99 ns. The allocation counts stayed at two. At 4,096 packets per second, the median differences correspond to approximately 3 ms of work per second for this operation in the emulator.

Use `--source <pinned checkout> --check-only --android-output <new directory>` to build both PIE test executables. On an isolated emulator of the matching ABI the command line for the test executable is `-test.v -test.cpu=1 -test.bench=BenchmarkDatagram -test.benchmem -test.benchtime=250ms -test.count=3`. The build script performs no device operations.
