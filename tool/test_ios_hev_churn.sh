#!/usr/bin/env bash
# Real HEV and Xray iOS binaries in a simulator application with a packet-flow
# test adapter and owned loopback endpoints. Does not install a VPN profile.
set -euo pipefail
[[ $# == 2 || ( $# == 3 && "$3" == --compile-only ) ]] || {
    echo "Usage: $0 HEV_SLICE OUTPUT [--compile-only]" >&2; exit 2;
}
root="$(cd "$(dirname "$0")/.." && pwd)"
hev="$(cd "$1" && pwd)"
mkdir -p "$2"
out="$(cd "$2" && pwd)"
: "${IOS_CHURN_XRAY_SLICE:?Set to the verified Xray r2 simulator slice directory}"
xray="$(cd "$IOS_CHURN_XRAY_SLICE" && pwd)"
[[ -f "$xray/XRay.framework/XRay" ]]
bundle=dev.tfox.security-runtime-probe
mkdir -p "$out/Probe.app"
cat "$root/tool/fixtures/macos_packet_bridge_probe.swift" "$root/tool/fixtures/ios_hev_churn.swift" > "$out/main.swift"
cat >> "$out/main.swift" <<'SWIFT'
import UIKit
final class ChurnDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey:Any]?) -> Bool {
        DispatchQueue.global().async {
            do {
                try PacketBridgeProbe.iosChurn()
                fflush(stdout)
                exit(0)
            } catch {
                fputs("IOS_CHURN_FAILED: \(error)\n", stderr)
                exit(1)
            }
        }
        return true
    }
}
UIApplicationMain(CommandLine.argc, CommandLine.unsafeArgv, nil, NSStringFromClass(ChurnDelegate.self))
SWIFT
python3 - "$out/Probe.app/Info.plist" "$bundle" <<'PY'
import plistlib,sys
with open(sys.argv[1],"wb") as target:
    plistlib.dump({"CFBundleIdentifier":sys.argv[2],"CFBundleExecutable":"Probe","CFBundleName":"Churn Probe",
        "CFBundlePackageType":"APPL","CFBundleVersion":"1","CFBundleShortVersionString":"1.0",
        "MinimumOSVersion":"15.0","LSRequiresIPhoneOS":True,"UIDeviceFamily":[1,2]},target)
PY
sdk="$(xcrun --sdk iphonesimulator --show-sdk-path)"
xcrun --sdk iphonesimulator swiftc -O -D PACKET_BRIDGE_IOS_APPLICATION \
    -target "$(uname -m)-apple-ios15.0-simulator" -sdk "$sdk" \
    -I "$hev/Headers" -L "$hev" -lhev-socks5-tunnel \
    -import-objc-header "$xray/XRay.framework/Headers/XRay.objc.h" -I "$xray/XRay.framework/Headers" \
    -F "$xray" -framework XRay -lresolv -framework UIKit -framework NetworkExtension -framework Security \
    "$root/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift" \
    "$out/main.swift" -o "$out/Probe.app/Probe"
if [[ "${3:-}" == --compile-only ]]; then exit 0; fi
[[ "${CI:-}" == true && "${GITHUB_ACTIONS:-}" == true ]] || { echo 'Runtime requires a disposable Actions simulator' >&2; exit 1; }
: "${SIMULATOR_UDID:?Set SIMULATOR_UDID to an already booted disposable iOS simulator}"
trap 'xcrun simctl uninstall "$SIMULATOR_UDID" "$bundle" >/dev/null 2>&1 || true' EXIT
codesign --force --sign - "$out/Probe.app"
xcrun simctl install "$SIMULATOR_UDID" "$out/Probe.app"
# The collector and simulator share this app-specific tmp directory on the runner.
xcrun simctl get_app_container "$SIMULATOR_UDID" "$bundle" data > "$out/simulator-data-dir"
SIMCTL_CHILD_GODEBUG=gctrace=1 python3 "$root/tool/run_apple_runtime_probe.py" --timeout 460 --ios-simulator "$SIMULATOR_UDID" -- \
    xcrun simctl launch --console "$SIMULATOR_UDID" "$bundle" 2>&1 | tee "$out/runtime.log"
grep -Fxq 'IOS_CHURN_PASS connections=600 request_bytes=3072000 reply_bytes=4915200' "$out/runtime.log" || {
    # simctl can write CRLF for a console attached to its PTY.
    tr -d '\r' < "$out/runtime.log" | grep -Fx 'IOS_CHURN_PASS connections=600 request_bytes=3072000 reply_bytes=4915200' >/dev/null
}
