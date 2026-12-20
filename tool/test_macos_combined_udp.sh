#!/usr/bin/env bash
# No network extension, routes, profiles, or privileged interfaces.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || {
    echo 'Use a disposable hosted macOS runner' >&2
    exit 2
}
pkg=packages/flutter_vless_macos/macos/flutter_vless_macos
hev="$pkg/Vendor/HevSocks5Tunnel.xcframework/macos-arm64_x86_64"
xr="$pkg/../XRay.xcframework/macos-arm64_x86_64"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Closed-loop return pressure on two SOCKS associations per IP family.
for scenario in control lossless lossless lossless recover; do
    echo "HEV pressure scenario=$scenario"
    bash tool/fixtures/hev-udp/ordinary-queue.sh "$hev/libhev-socks5-tunnel.a" "$scenario" 4000
done

# Use the same binaries and packet bridge as the app. Each request and reply
# fills one MTU after the IPv4/IPv6 and UDP headers are added.
xcrun swiftc -O -parse-as-library -I "$hev/Headers" -L "$hev" -lhev-socks5-tunnel \
    -I "$pkg/Sources/CXRay/include" -lresolv "$xr/libXRay.a" \
    -D FLUTTER_VLESS_MACOS_HARDENED_HEV -D MACOS_HEV_EMBEDDED_UDP_PROBE \
    "$pkg/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift" \
    tool/fixtures/macos_packet_bridge_probe.swift tool/fixtures/macos_embedded_udp_probe.swift \
    -o "$tmp/probe"
for mode in ipv4 ipv6 fakedns fakedns6; do
    case "$mode" in
        ipv4|fakedns) size=3972 ;;
        ipv6|fakedns6) size=3952 ;;
    esac
    python3 tool/run_apple_runtime_probe.py --timeout 30 -- "$tmp/probe" "$mode" "$size" "$size" | tee "$tmp/$mode.log"
    grep -Fq "UDP_POLICY=gogc=100 gomemlimit_bytes=201326592" "$tmp/$mode.log"
    grep -Fq "PASS embedded UDP mode=$mode exact request=$size exact reply=$size" "$tmp/$mode.log"
done
