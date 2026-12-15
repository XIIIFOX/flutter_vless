#!/usr/bin/env bash
# Compare stock, observed stock and bounded HEV 2.15.0 on the simulator SDK. The simulator binary
# in Tun2SocksKit 5.15.0 itself contains only stubs returning -2.
set -euo pipefail
[[ $# == 2 || ( $# == 3 && "$3" == --compile-only ) ]] || {
    echo "Usage: $0 HEV_SOURCE OUTPUT [--compile-only]" >&2; exit 2;
}
root="$(cd "$(dirname "$0")/.." && pwd)"
original="$(cd "$1" && pwd)"
mkdir -p "$2"
results="$(cd "$2" && pwd)"
: "${IOS_UDP_XRAY_SLICE:?Set to the verified Xray r2 simulator slice directory}"
xray="$(cd "$IOS_UDP_XRAY_SLICE" && pwd)"
[[ -f "$xray/XRay.framework/XRay" ]]
sdk="$(xcrun --sdk iphonesimulator --show-sdk-path)"
target="$(uname -m)-apple-ios15.0-simulator"
cc="xcrun --sdk iphonesimulator clang"
bundle=dev.tfox.security-runtime-probe
compile_probe() {
    local out="$results/$1"
    local src="$out/source"
    mkdir -p "$out/Probe.app" "$out/Headers"
    python3 -B "$root/tool/fixtures/ios_udp_ab.py" "$original" "$out" "$1"
    make -C "$src" -j4 REV_ID=00c7eb9 PP="$cc" CC="$cc" CFLAGS="-target $target -isysroot $sdk" static > "$out/build.log" 2>&1 || {
        tail -60 "$out/build.log" >&2; exit 1;
    }
    local lib=libhev-socks5-tunnel.a
    xcrun libtool -static -o "$out/$lib" "$src/bin/$lib" "$src/third-part/lwip/bin/liblwip.a" \
        "$src/third-part/yaml/bin/libyaml.a" "$src/third-part/hev-task-system/bin/libhev-task-system.a" 2>> "$out/build.log"
    cp "$src/src/hev-main.h" "$out/Headers/hev-socks5-tunnel.h"
    cp "$root/third_party/hev-macos-candidate/module.modulemap" "$out/Headers/"
    xcrun nm -gjU "$out/$lib" > "$out/exports.txt" 2>> "$out/build.log"
    grep -Fxq _hev_task_io_socket_recvmmsg "$out/exports.txt"
    grep -Fxq _hev_socks5_udp_recvmmsg "$out/exports.txt"
    shasum -a 256 "$out/$lib" "$xray/XRay.framework/XRay" >> "$out/build-info.txt"
    python3 -B "$root/tool/fixtures/ios_udp.py" generate "$out"
    python3 - "$out/Probe.app/Info.plist" "$bundle" <<'PY'
import plistlib,sys
with open(sys.argv[1],"wb") as target:
    plistlib.dump({"CFBundleIdentifier":sys.argv[2],"CFBundleExecutable":"Probe","CFBundleName":"UDP Probe",
        "CFBundlePackageType":"APPL","CFBundleVersion":"1","CFBundleShortVersionString":"1.0",
        "MinimumOSVersion":"15.0","LSRequiresIPhoneOS":True,"UIDeviceFamily":[1,2]},target)
PY
    local swift="$root/ios/flutter_vless/Sources"
    xcrun --sdk iphonesimulator swiftc -O -D FV_VIDEO_DRAIN -D FV_VIDEO_RECOVERY \
        -target "$target" -sdk "$sdk" -I "$out/Headers" -L "$out" -lhev-socks5-tunnel \
        -import-objc-header "$xray/XRay.framework/Headers/XRay.objc.h" -I "$xray/XRay.framework/Headers" \
        -F "$xray" -framework XRay -lresolv -framework UIKit -framework Security \
        "$swift/flutter_vless_privacy/LocalProxyAccessPolicy.swift" \
        "$swift/flutter_vless_privacy/XrayServiceTags.swift" \
        "$swift/flutter_vless_tunnel_support/TunnelHEVLogPolicy.swift" \
        "$out/main.swift" -o "$out/Probe.app/Probe"
}
variants=(stock single drain)
for variant in "${variants[@]}"; do compile_probe "$variant"; done
if [[ "${3:-}" == --compile-only ]]; then exit 0; fi
[[ "${GITHUB_ACTIONS:-}" == true && "${IOS_UDP_RUNNER:-}" == github-hosted &&
   "${GITHUB_REF:-}" == refs/heads/fr/macos-connected-progress-cpu ]] || {
    echo 'Runtime requires a disposable Actions simulator' >&2; exit 1;
}
udid="$(xcrun simctl create 'UDP video' com.apple.CoreSimulator.SimDeviceType.iPhone-16)"
trap 'xcrun simctl shutdown "$udid" || true; xcrun simctl delete "$udid" || true' EXIT
xcrun simctl boot "$udid"
xcrun simctl bootstatus "$udid" -b
status=0
for variant in "${variants[@]}"; do
    codesign --force --sign - "$results/$variant/Probe.app"
done
# The very first launch saw a deficit before the first Xray counter.
# Bracket the other cases with the exact same signed, instrumented binary.
for trial in single drain stock single-repeat; do
    variant="${trial%-repeat}"
    out="$results/$trial"
    mkdir -p "$out"
    echo "IOS_UDP_TRIAL=$trial"
    app="$results/$variant/Probe.app"
    shasum -a 256 "$app/Probe" | cut -d' ' -f1 >> "$out/build-info.txt"
    xcrun simctl install "$udid" "$app"
    SIMCTL_CHILD_FV_VIDEO_SECONDS=60 python3 "$root/tool/run_apple_runtime_probe.py" --timeout 150 --ios-simulator "$udid" -- \
        xcrun simctl launch --console "$udid" "$bundle" 2>&1 | tee "$out/runtime.log" || status=$?
    # Keep the raw and reconciled counters even if the simulator reported loss.
    python3 -B "$root/tool/fixtures/ios_udp.py" analyze "$out" "$variant" || status=1
    xcrun simctl uninstall "$udid" "$bundle"
done
exit "$status"
