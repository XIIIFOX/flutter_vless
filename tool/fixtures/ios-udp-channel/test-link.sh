#!/usr/bin/env bash
# Verify both static archive orders and the no-Xray fallback. Pass the
# published r2 XCFramework as the optional second argument to test it too.
set -euo pipefail
dir="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$dir/../../.." && pwd)"
candidate="$1"
legacy="${2:-}"
hev="$root/ios/flutter_vless/Vendor/HevSocks5Tunnel.xcframework"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/main.c" <<'C'
#include "flv_udp_receiver.h"
extern int hev_socks5_tunnel_flutter_vless_udp_recovery(void);
#ifdef CANDIDATE
extern void XRayEnablePacketTunnelUDPV1(void);
#elif defined(LEGACY)
extern void XRaySetMemoryLimit(void);
#endif
int main(void) {
    if (hev_socks5_tunnel_flutter_vless_udp_recovery() != 1) return 1;
    const struct fv_udp_receiver_v1 *api = flv_udp_receiver_v1();
#ifdef CANDIDATE
    XRayEnablePacketTunnelUDPV1();
    if (!api || !api->attach || !api->retire || !api->pop || !api->finish) return 2;
    if (api->attach(-1)) return 3;
#else
#ifdef LEGACY
    XRaySetMemoryLimit();
#endif
    if (api) return 4;
#endif
    return 0;
}
C
for target in arm64-apple-ios15.0 arm64-apple-ios15.0-simulator x86_64-apple-ios15.0-simulator; do
    sdk=iphoneos
    slice=ios-arm64
    if [[ "$target" == *simulator ]]; then
        sdk=iphonesimulator
        slice=ios-arm64_x86_64-simulator
    fi
    lib="$hev/$slice/libhev-socks5-tunnel.a"
    core="$candidate/$slice/XRay.framework/XRay"
    flags=(-target "$target" -isysroot "$(xcrun --sdk "$sdk" --show-sdk-path)"
           -I "$root/third_party/xray-ios-udp" -O2 -Wl,-dead_strip -framework CoreFoundation
           -framework Foundation -framework Security -framework SystemConfiguration -lresolv -lz)
    for variant in standalone hev-first xray-first published; do
        case "$variant" in
            standalone) libs=("$lib") ;;
            published)
                [[ -n "$legacy" ]] || continue
                libs=(-DLEGACY "$lib" "$legacy/$slice/XRay.framework/XRay") ;;
            hev-first) libs=(-DCANDIDATE "$lib" "$core") ;;
            xray-first) libs=(-DCANDIDATE "$core" "$lib") ;;
        esac
        xcrun clang "$tmp/main.c" "${flags[@]}" "${libs[@]}" -o "$tmp/probe"
        symbol="$(xcrun nm -m "$tmp/probe" | grep ' external _flv_udp_receiver_v1$')"
        [[ "$symbol" == *'(__TEXT,__text)'* ]]
        if [[ "$variant" == *-first ]]; then
            [[ "$symbol" != *weak* ]]
        else
            [[ "$symbol" == *weak* ]]
        fi
        if [[ "$target" == "$(uname -m)-apple-ios15.0-simulator" && -n "${SIMULATOR_UDID:-}" ]]; then
            xcrun simctl spawn "$SIMULATOR_UDID" "$tmp/probe"
        fi
        echo "PASS $target $variant"
    done
done

# Exercise the real iOS HEV retry budget and the linked Xray registry in the
# same process. This fixture supplies the SOCKS server and two accepted peers.
if [[ -n "${SIMULATOR_UDID:-}" ]]; then
    for mode in control lossless recover; do
        echo "Linked iOS UDP $mode"
        ORDINARY_SIMULATOR_UDID="$SIMULATOR_UDID" \
        IOS_CHANNEL_XRAY="$candidate/ios-arm64_x86_64-simulator/XRay.framework/XRay" \
        bash "$dir/../hev-udp/ordinary-queue.sh" \
            "$hev/ios-arm64_x86_64-simulator/libhev-socks5-tunnel.a" "$mode" 1500
    done
fi
