#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HEV_DIR="${1:?Pass the directory containing the HEV static library and Headers}"
MODE="${2:-}"
XRAY_SLICE="${3:-}"
case "$MODE" in ''|--compile-only|--compile-embedded-udp|--compile-native-tcp-utun|--compile-native-tcp-churn|--compile-native-tcp-utun-shipped) ;; *) echo 'Unknown packet proof argument' >&2; exit 2 ;; esac
OUT="${4:-$ROOT/build/macos_packet_bridge_probe}"
mkdir -p "$OUT"
XRAY_FLAGS=()
if [[ -n "$XRAY_SLICE" ]]; then
  [[ -n "$MODE" ]] || { echo 'Pass a compile mode for an embedded Xray probe' >&2; exit 2; }
  XRAY_FLAGS=(-D MACOS_HEV_XRAY -I "$ROOT/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/CXRay/include"
              -lresolv "$XRAY_SLICE/libXRay.a")
  if grep -Fq XRaySetDesktopVPNMemoryLimit "$XRAY_SLICE/Headers/XRay.objc.h"; then
    XRAY_FLAGS+=(-D MACOS_HEV_DESKTOP_MEMORY)
  fi
fi
BRIDGE_SOURCE="${5:-$ROOT/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift}"
SOURCES=("$BRIDGE_SOURCE" "$ROOT/tool/fixtures/macos_packet_bridge_probe.swift")
if [[ "$MODE" == --compile-embedded-udp ]]; then
  [[ -n "$XRAY_SLICE" ]] || { echo 'The embedded UDP probe requires an Xray slice' >&2; exit 2; }
  XRAY_FLAGS+=(-D MACOS_HEV_EMBEDDED_UDP_PROBE)
  SOURCES+=("$ROOT/tool/fixtures/macos_embedded_udp_probe.swift")
fi
UTUN_FLAGS=()
if [[ "$MODE" == --compile-native-tcp-utun || "$MODE" == --compile-native-tcp-churn ]]; then
  [[ -n "$XRAY_SLICE" ]] || { echo 'The hosted native TCP probe requires an Xray slice' >&2; exit 2; }
  grep -Fq XRayGetRuntimeMemoryPolicy "$XRAY_SLICE/Headers/XRay.objc.h" || { echo "The hosted native TCP probe requires the prepared Go policy SDK" >&2; exit 2; }
  grep -Fq XRayGetDesktopVPNRuntimeMetrics "$XRAY_SLICE/Headers/XRay.objc.h" || { echo 'The hosted native TCP probe requires the Go runtime metrics SDK' >&2; exit 2; }
  UTUN_FLAGS=(-D MACOS_HEV_NATIVE_TCP_UTUN -import-objc-header "$ROOT/tool/fixtures/macos_native_tcp_utun_probe.h")
  SOURCES+=("$ROOT/tool/fixtures/macos_native_tcp_utun_probe.swift")
  if [[ "$MODE" == --compile-native-tcp-churn ]]; then
    grep -q fv_hev_tcp_session_stats "$HEV_DIR/Headers/hev-socks5-tunnel.h" || { echo 'Missing instrumented HEV session counters' >&2; exit 2; }
    UTUN_FLAGS+=(-D MACOS_TCP_CHURN)
    if grep -q XRayGetChurnRuntimeMetrics "$XRAY_SLICE/Headers/XRay.objc.h"; then
      UTUN_FLAGS+=(-D MACOS_CHURN_GO_DIAGNOSTICS -Xcc -DMACOS_CHURN_GO_DIAGNOSTICS)
      SOURCES+=("$ROOT/tool/fixtures/macos_video_churn.swift")
    fi
  fi
fi
if [[ "$MODE" == --compile-native-tcp-utun-shipped ]]; then
  [[ -n "$XRAY_SLICE" ]] || { echo 'The hosted shipped comparison requires the published Xray slice' >&2; exit 2; }
  xray_exports=$(xcrun nm -gjU "$XRAY_SLICE/libXRay.a")
  hev_exports=$(xcrun nm -gjU "$HEV_DIR/libhev-socks5-tunnel.a")
  if grep -Eq '^_XRay(SetDesktopVPNMemoryLimit|RefreshDesktopMemoryLimit|GetRuntimeMemoryPolicy|GetDesktopVPNRuntimeMetrics)$' <<< "$xray_exports" ||
     grep -Fxq '_hev_socks5_tunnel_flutter_vless_max_mtu' <<< "$hev_exports" ||
     [[ -f "$HEV_DIR/Headers/fv-packet-mailbox.h" ]]; then
    echo 'The shipped comparison cannot use a prepared Xray or hardened HEV archive' >&2
    exit 2
  fi
  compat="$ROOT/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_core_compat/DesktopMemoryPolicy.m"
  xcrun clang -mmacosx-version-min=13.0 -c "$compat" -o "$OUT/desktop-compat.o"
  XRAY_FLAGS+=("$OUT/desktop-compat.o")
  UTUN_FLAGS=(-D MACOS_HEV_NATIVE_TCP_UTUN -D MACOS_HEV_NATIVE_SHIPPED
              -import-objc-header "$ROOT/tool/fixtures/macos_native_tcp_utun_probe.h")
  SOURCES+=("$ROOT/tool/fixtures/macos_native_tcp_utun_probe.swift")
fi
MAILBOX_FLAGS=()
case "${FLUTTER_VLESS_HEV_JOIN_QUIT:-0}" in
  0) ;;
  1)
    [[ "$MODE" == --compile-native-tcp-utun ]] || { echo 'Quit join requires the native TCP probe' >&2; exit 2; }
    UTUN_FLAGS+=(-D MACOS_PROBE_JOIN_QUIT)
    SOURCES+=("$ROOT/tool/fixtures/macos_probe_worker_stop.swift")
    ;;
  *) echo 'FLUTTER_VLESS_HEV_JOIN_QUIT must be 0 or 1' >&2; exit 2 ;;
esac
if [[ -f "$HEV_DIR/Headers/fv-packet-mailbox.h" ]]; then
  MAILBOX_FLAGS=(-D FLUTTER_VLESS_MACOS_PACKET_MAILBOX -D FLUTTER_VLESS_MACOS_PACKET_MAILBOX_TESTING)
fi
xcrun swiftc -O -parse-as-library \
  -I "$HEV_DIR/Headers" -L "$HEV_DIR" -lhev-socks5-tunnel \
  ${XRAY_FLAGS[@]+"${XRAY_FLAGS[@]}"} \
  ${MAILBOX_FLAGS[@]+"${MAILBOX_FLAGS[@]}"} \
  ${UTUN_FLAGS[@]+"${UTUN_FLAGS[@]}"} \
  "${SOURCES[@]}" -o "$OUT/probe"
if [[ -n "$MODE" ]]; then exit 0; fi
[[ "${CI:-}" == true && "${GITHUB_ACTIONS:-}" == true ]] || {
  echo 'Actual HEV packet proof requires CI=true and GITHUB_ACTIONS=true' >&2; exit 1;
}
python3 "$ROOT/tool/run_apple_runtime_probe.py" --timeout 120 -- "$OUT/probe" 2>&1 | tee "$OUT/runtime.log"
python3 - "$OUT/runtime.log" <<'PY'
from pathlib import Path
import os, re, sys
text=Path(sys.argv[1]).read_text()
for marker in ['PASS bulk integrity: 8 MiB download',
    'PASS shipped HEV: IPv6 TCP exact target and nonce through IPv4 SOCKS and AF_INET6 packetFlow',
    'PASS shipped HEV: IPv6 UDP exact target and nonce through IPv4 SOCKS and AF_INET6 packetFlow',
    'PASS shipped HEV: packetFlow -> owned datagram bridge -> HEV TCP -> loopback SOCKS -> packetFlow; clean shutdown']:
    assert marker in text, marker
assert 'FAIL' not in text, 'HEV packet proof reported failure'
timing = re.findall(r'^APPLE_HEV_LIFECYCLE firstPacketMs=([0-9]+) stoppedMs=([0-9]+)$', text, re.M)
assert len(timing) == 1, 'Missing or duplicate macOS packet lifecycle timing'
first, stopped = map(int, timing[0])
assert first < 5000 and stopped < 5000, 'HEV packet lifecycle exceeded its deadline'
if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
    with Path(summary).open('a', encoding='utf-8') as stream:
        stream.write(f'\n- macOS local HEV bridge returned its first packet in {first} ms and stopped in {stopped} ms.\n')
print('PASS macOS shipped HEV: IPv4 TCP bulk, IPv6 TCP/UDP over IPv4 proxy, clean shutdown')
PY
