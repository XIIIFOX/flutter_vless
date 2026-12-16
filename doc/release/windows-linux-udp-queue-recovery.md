# UDP recovery on Windows and Linux

The [macOS incident](udp-transfer-and-close.md#an-hour-on-the-guarded-forwarding-path)
combined packet loss with a persistent switch to socket forwarding. No
equivalent dependence on a missing packet was found in the Windows
workers examined here. **Windows can still lose packets.**

## Paths checked

* The [Windows setup](../../lib/src/setup/windows.dart) at `ab342907`
  pins Xray 26.11.9-r1, tun2socks 2.6.0 and Wintun 0.14.1. The
  [Wintun transport workflow](../../.github/workflows/windows-runtime.yml)
  uses the [r2 Xray installer](https://github.com/XIIIFOX/flutter_vless/blob/6f45bac67ab5d744e08158feb0888a311d5ec835/tool/windows/install_published_runtime.py).
  Both builds use Core `676eaf66`. Its
  [SOCKS UDP callback](https://github.com/XTLS/Xray-core/blob/676eaf66f8f05d4d558ee7a74b4736623d3feeb9/proxy/socks/server.go)
  writes a datagram and releases the buffer. The separate
  [dispatcher cache](https://github.com/XTLS/Xray-core/blob/676eaf66f8f05d4d558ee7a74b4736623d3feeb9/transport/internet/udp/dispatcher.go)
  releases a packet on saturation. Neither waits for a rolling delivery
  proof from HEV.
* The Example worker and DLL hashes match the setup pins. The worker's
  embedded build metadata identifies [tun2socks 4127937](https://github.com/xjasonlyu/tun2socks/blob/4127937ea7c450a5230b273f406c9410acec2be7/tunnel/udp.go)
  and [wireguard-go f333402bd9cb](https://raw.githubusercontent.com/WireGuard/wireguard-go/f333402bd9cb/tun/tun_windows.go).
  On [Wintun allocation overflow](https://raw.githubusercontent.com/WireGuard/wintun/0.14.1/api/wintun.h)
  the latter skips the affected frame and attempts the next allocation.
  The batch write can report success despite that loss.
* The [diagnostic FIFO](../../tool/windows/udp_ring_queue.go.in)
  only retries a refusal **before** the driver takes ownership.
  Admission is bounded by 4,096 frames and 4 MiB. A submitted, expired
  or terminally failed frame leaves the queue. An empty queue releases
  the worker and subsequent writes are direct. The separate
  [adaptive buffer](../../third_party/tun2socks-udp-queue/README.md)
  reserves receive capacity per socket, with release on close. It has
  no per-packet debt. Neither experiment changes the shipped worker.
* The [Flutter plugin](../../pubspec.yaml) has no Linux desktop target.
  Linux in the [private forwarder](../../third_party/tun2socks-native/README.md)
  serves Android descriptor development. Linux cross-compilation below
  checks portable code only. It gives no Linux TUN performance result.

## Recovery in existing Actions data

In the Windows 2025 [IPv6 hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49700375842)
the instrumented worker kept the original drop policy. A natural refusal
episode cost [1,544 packets](evidence/udp-progress-2026-12-16/windows-losses.csv).
The [three checkpoints](evidence/udp-progress-2026-12-16/windows-checkpoints.csv)
record the same deficit once. The next five-second interval delivered
20,480 packets. The remaining 561 intervals delivered 11,489,279 packets
with no second missing range.

The table uses [five-second samples](evidence/udp-progress-2026-12-16/windows-intervals.csv)
from the same worker pair. Select run `49700375842`, exclude the interval
790.016–795.016 s and take the 60 adjacent samples on each side.
Both groups have complete worker coverage and no TCP wave.

| Elapsed seconds | Verified packets | Median process CPU % | Median ETW CPU % | Xray / tun2socks ETW medians % |
|---|---:|---:|---:|---:|
| 490.016–790.016 | 1,228,800 | 20.63 | 21.16 | 11.81 / 9.36 |
| 795.016–1,095.016 | 1,228,800 | 19.84 | 20.83 | 11.50 / 9.24 |

This episode shows no lasting increase in CPU. The hour still failed
delivery. In separate [injected pressure runs](evidence/udp-progress-2026-12-16/windows-ring.csv)
the FIFO drained 5,703/5,703 frames on Windows 2022 and 5,688/5,688 on
Windows 2025. The latter [lost 1,357 packets after adapter acceptance](udp-transfer-and-close.md#replaying-refusal-at-the-adapter)
outside the pulses. Neither queue run saw a natural refusal.

## Regression checks

The [portable queue test](../../tool/windows/udp_ring_queue_test.go.in)
uses the same queue across repeated refusals, submissions without a
receiver acknowledgement and a terminal error. A persistent refusal
also exercises expiry. Each recovery must allow 4,096 direct writes using
the caller's storage, in order, without changing queue counters.
The [Python test](../../tool/windows/test_runtime_udp_ring.py) runs these
cases in the existing pressure workflow. It also checks that a successful
drain with one missing receiver packet fails end-to-end verification.

Locally on macOS ARM64, Go 1.23.1 completed three race-enabled passes
of the full queue and adaptive socket suites. All 148 Windows UDP Python
tests passed. The queue and adaptive proxy tests compiled for Windows
and Linux AMD64. The Windows worker cross-compiled in `drop`, `queue`
and `native` modes. These local tests use no VPN or driver.

From the repository root with Go 1.23.1, Python 3.12 and a clean source
copy of tun2socks `4127937` in `$SRC`, reproduce the checks with

```sh
set -e
for p in 'test_runtime_udp*.py' 'test_report_udp*.py'
do
  python3 -B -m unittest discover -s tool/windows -p "$p"
done
work=$(mktemp -d)
for f in udp_ring_queue.go udp_ring_queue_test.go
do
  cp "tool/windows/$f.in" "$work/$f"
done
(cd "$work" && go test -count=3 -race udp_ring_queue.go udp_ring_queue_test.go)
python3 -B third_party/tun2socks-udp-queue/prepare.py windows "$SRC" "$work/socket"
(cd "$SRC" && go test -race -count=3 -mod=readonly -vet=off \
  -overlay "$work/socket/overlay.json" -run '^TestFV' ./proxy)
for mode in drop queue native
do
  FV_WINTUN_RING="$mode" FV_WINTUN_ISOLATE_SENDER=1 UDP_DURATION=checkpointabba-ipv6 \
    python3 -B tool/windows/runtime_udp_checkpoint.py --test "$SRC"
done
```
