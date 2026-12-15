#!/usr/bin/env bash
# Produce unsigned fixtures only. No signing, installation, VPN or profile operations.
set -euo pipefail
[[ $# == 2 && ( "$1" == stock || "$1" == diagnostic ) ]] || {
    echo 'Usage: bash tool/build_ios_udp_device.sh stock|diagnostic INPUT_DIRECTORY' >&2
    exit 2
}
cd "$(dirname "$0")/.."
base="$(cd "$2" && pwd)"
out="$base/unsigned-$1"
xray="$base/XRay.xcframework/ios-arm64"
hev="$base/HevSocks5Tunnel.xcframework/ios-arm64"
swift=ios/flutter_vless/Sources
check() {
    [[ "$(shasum -a 256 "$1" | cut -d' ' -f1)" == "$2" ]] || {
        echo "Unexpected input $1" >&2
        exit 1
    }
}
check "$hev/libhev-socks5-tunnel.a" 37e6f00635a3cb8dd9daf102d3f2c56cba1811713a021b221c618bba06fa93be
check "$xray/XRay.framework/XRay" e3b8161a0925ca3aef4b900410699d419716b949aadea9d860252705c98d6f5f
mkdir "$out"
if [[ "$1" == diagnostic ]]; then
    src="$out/producer"
    mkdir "$src"
    (
        git archive 369900f8f02dfcf28a0e7bec67778673638c6387 tool/build_apple_core_preview.sh third_party/xray-{balancer-diagnostics,mobile,native-dns,vpn-routing} | tar -xf - -C "$src"
        cd "$src"
        export PATH="$(cd third_party/xray-mobile; go env GOROOT)/bin:$PATH"
        sed -i '' -e '1s/.*/\/\/go:build ios/' -e 's/GetDesktopVPNRuntimeMetrics/GetProbeRuntimeMetrics/g' third_party/xray-mobile/desktop_vpn_metrics.go
        cat > third_party/xray-mobile/probe_ios.go <<'EOF'
package XRay

import (
	"runtime"
	"runtime/debug"
)

func SetProbePolicy(arm string) bool {
	switch arm {
	case "stock":
	case "p1":
		runtime.GOMAXPROCS(1)
	case "p2":
		runtime.GOMAXPROCS(2)
	case "gc50":
		debug.SetGCPercent(50)
	case "p1gc50":
		runtime.GOMAXPROCS(1)
		debug.SetGCPercent(50)
	default:
		return false
	}
	return true
}
EOF
        gofmt -w third_party/xray-mobile/probe_ios.go
        [[ "$(go env GOVERSION)" == go1.27.3 ]]
        bash tool/build_apple_core_preview.sh ios "$out/metrics" --vpn-routing --balancer-diagnostics
    )
    xray="$out/metrics/XRay.xcframework/ios-arm64"
    python3 -B tool/fixtures/ios_udp_device.py prepare-diagnostic "$out"
else
    python3 -B tool/fixtures/ios_udp_device.py prepare "$out"
fi
xcrun --sdk iphoneos swiftc -O -D FV_VIDEO_DRAIN -D FV_VIDEO_RECOVERY -target arm64-apple-ios15.0 -sdk "$(xcrun --sdk iphoneos --show-sdk-path)" \
    -I "$hev/Headers" -L "$hev" -lhev-socks5-tunnel \
    -import-objc-header "$xray/XRay.framework/Headers/XRay.objc.h" -I "$xray/XRay.framework/Headers" \
    -F "$xray" -framework XRay -lresolv -framework UIKit -framework Security \
    "$swift/flutter_vless_privacy/LocalProxyAccessPolicy.swift" \
    "$swift/flutter_vless_privacy/XrayServiceTags.swift" \
    "$swift/flutter_vless_tunnel_support/TunnelHEVLogPolicy.swift" \
    "$out/main.swift" -o "$out/Probe.app/Probe"
echo "Unsigned application at $out/Probe.app"
