# HEV macOS 2.15.0-r2

The macOS Packet Tunnel uses this universal static library on Intel and Apple
Silicon. Example resolves it automatically through SwiftPM. The extension
continues to check for a 4000-byte tunnel MTU at startup.

An Intel test process stopped during a reconnect with HEV r1. The first
recorded exception occurred in the macOS stack check on the HEV session
thread. The test used the native HEV and Xray libraries with the production
Swift packet bridge on a hosted Mac. Activation of a signed Network Extension
is a separate check. [Intel diagnostic run](https://github.com/XIIIFOX/flutter_vless/actions/runs/47560755686/attempts/2)

Revision r2 allocates the TCP ring buffer and UDP batch buffers on the heap
for the lifetime of the session. It also disables Nagle on the accepted lwIP
TCP connection so the worker can send a short final segment while an earlier
segment is awaiting acknowledgement.

Both native builds passed the 4000-byte MTU, IPv4 and IPv6 forwarding,
shutdown and concurrent counter checks. On Intel the largest static stack
frames in the TCP, UDP and SOCKS client code measured 1,096, 184 and 392 bytes.
On Apple Silicon they measured 1,136, 208 and 416 bytes. Each slice of the
universal archive matched the library tested on the corresponding runner.
[Producer build and checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47562276532)

The separate hosted transfer comparison records exact delivery, throughput,
CPU and memory on Intel and Apple Silicon. [Traffic comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47562280039)

- Upstream HEV `2.15.0`, commit `00c7eb9ad7ca381b0f1fee880abc1077fe9b93be`
- Producer commit `09b80d5d79f0b16f477acd68da7f309782a0b1ed`
- [HevSocks5Tunnel.xcframework.zip](https://github.com/XIIIFOX/flutter_vless/releases/download/hev-macos-v2.15.0-r2/HevSocks5Tunnel.xcframework.zip) SHA-256 `4ea5f5c0e654ad0071ae8db8278f0d1c441dc80d6a1d4b296e1a2fab9e5a9dfb`
- Manifest SHA-256 `88c41307be97c728bc177b9249fa3e9f834a59a26f30b9371e52df6114d7bcd8`
