#!/usr/bin/env bash
# CI-only iOS simulator HEV binary proof using the macOS bridge as a test adapter.
# This does not exercise the iOS provider's utun descriptor discovery or NE path.
# Default mode exercises the resolved iOS simulator runtime. The device mode links
# the same fixture against the arm64 device library.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HEV_DIR="${1:?Pass the matching simulator or device directory of the shipped HevSocks5Tunnel.xcframework}"
MODE="${2:-}"
case "$MODE" in ''|--compile-only|--device-compile-only) ;; *) echo 'Unknown packet proof argument' >&2; exit 2 ;; esac
OUT="$ROOT/build/ios_packet_bridge_probe"
if [[ "$MODE" == --device-compile-only ]]; then OUT="$ROOT/build/ios_device_packet_bridge_probe"; fi
BUNDLE=dev.tfox.security-runtime-probe
mkdir -p "$OUT/Probe.app"
python3 - "$ROOT" "$OUT" <<'PY'
from pathlib import Path
import os, plistlib, sys
root,out=map(Path,sys.argv[1:])
fixture=(root/'tool/fixtures/macos_packet_bridge_probe.swift').read_text()
wrapper='''
import UIKit
// simctl launch can exit with status zero without relaying the last lines.
// The host must see the exact end marker before this app exits. The file
// records both sides of the exchange and never substitutes for the log.
private func finishBridgeProbe() throws {
    let files = FileManager.default
    guard let token = ProcessInfo.processInfo.environment["HEV_PROBE_ID"],
          UUID(uuidString: token)?.uuidString == token else { throw POSIXError(.EINVAL) }
    let prefix = files.temporaryDirectory.appendingPathComponent("hev-" + token)
    let ready = prefix.appendingPathExtension("ready")
    let ack = prefix.appendingPathExtension("ack")
    let done = prefix.appendingPathExtension("done")
    guard ![ready, ack, done].contains(where: { files.fileExists(atPath: $0.path) })
        else { throw POSIXError(.EEXIST) }
    try Data(token.utf8).write(to: ready, options: .atomic)
    print("HEV_IOS_SIMULATOR_PACKET_BRIDGE_PASS")
    print("HEV_OUTPUT_END=" + token)
    guard fflush(stdout) == 0 else { throw POSIXError(.EIO) }
    let until = ProcessInfo.processInfo.systemUptime + 3
    while !files.fileExists(atPath: ack.path) {
        guard ProcessInfo.processInfo.systemUptime < until else { throw POSIXError(.ETIMEDOUT) }
        usleep(20_000)
    }
    try files.moveItem(at: ready, to: done)
}

final class PacketBridgeDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey:Any]?) -> Bool {
        DispatchQueue.global().async {
            do {
                #if IOS_HEV_SESSION_BUFFERS
                try PacketBridgeProbe.measuredTransfer(connection: 1)
                try PacketBridgeProbe.measuredTransfer(connection: 2)
                try PacketBridgeProbe.checkConcurrentSessions()
                #else
                try PacketBridgeProbe.main()
                #endif
                try finishBridgeProbe()
                exit(0)
            } catch {
                fputs("HEV_IOS_SIMULATOR_PACKET_BRIDGE_FAILED\\n", stderr)
                exit(1)
            }
        }
        return true
    }
}
UIApplicationMain(CommandLine.argc, CommandLine.unsafeArgv, nil, NSStringFromClass(PacketBridgeDelegate.self))
'''
if os.environ.get('REQUIRE_IOS_HEV_SESSION_BUFFERS') == '1':
    fixture += '\n'+(root/'tool/fixtures/ios_hev_sessions.swift').read_text()
(out/'main.swift').write_text(fixture+'\n'+wrapper)
with (out/'Probe.app/Info.plist').open('wb') as file:
    plistlib.dump({'CFBundleIdentifier':'dev.tfox.security-runtime-probe','CFBundleExecutable':'Probe',
        'CFBundleName':'HEV Packet Probe','CFBundlePackageType':'APPL','CFBundleVersion':'1',
        'CFBundleShortVersionString':'1.0','MinimumOSVersion':'15.0','LSRequiresIPhoneOS':True,
        'UIDeviceFamily':[1,2]},file)
PY
if [[ "$MODE" == --device-compile-only ]]; then
    sdk_name=iphoneos
    TARGET=arm64-apple-ios15.0
else
    sdk_name=iphonesimulator
    ARCH="$(uname -m)"
    case "$ARCH" in arm64|x86_64) ;; *) echo "Unsupported simulator architecture: $ARCH" >&2; exit 1 ;; esac
    TARGET="$ARCH-apple-ios15.0-simulator"
fi
flags=(-D PACKET_BRIDGE_IOS_APPLICATION)
if [[ "${REQUIRE_IOS_HEV_SESSION_BUFFERS:-0}" == 1 ]]; then flags+=(-D IOS_HEV_SESSION_BUFFERS); fi
SDK="$(xcrun --sdk "$sdk_name" --show-sdk-path)"
xcrun --sdk "$sdk_name" swiftc -O "${flags[@]}" -target "$TARGET" -sdk "$SDK" \
    -I "$HEV_DIR/Headers" -L "$HEV_DIR" -lhev-socks5-tunnel -framework UIKit -framework NetworkExtension \
    "$ROOT/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift" \
    "$OUT/main.swift" -o "$OUT/Probe.app/Probe"
echo 'PROBE_PHASE=ios-hev-compile-complete'
if [[ "$MODE" == --compile-only || "$MODE" == --device-compile-only ]]; then exit 0; fi
[[ "${CI:-}" == true && "${GITHUB_ACTIONS:-}" == true ]] || {
    echo 'Actual HEV packet proof requires CI=true and GITHUB_ACTIONS=true' >&2; exit 1;
}
: "${SIMULATOR_UDID:?Set SIMULATOR_UDID to an already booted disposable iOS simulator}"
# Run sequentially after the privacy probe, which owns the same fixed bundle
# and has already uninstalled it. The existing supervisor knows this identity.
launched_at=""
cleanup() {
    local status=$?
    trap - EXIT
    if [[ "$status" -ne 0 && -n "$launched_at" ]]; then
        local ready=0 ack=0 done=0
        [[ ! -f "$prefix.ready" ]] || ready=1
        [[ ! -d "$prefix.ack" ]] || ack=1
        [[ ! -f "$prefix.done" ]] || done=1
        echo "HEV_OUTPUT_READY=$ready HEV_OUTPUT_ACK=$ack HEV_OUTPUT_DONE=$done" | tee -a "$OUT/runtime.log" || true
        python3 "$ROOT/tool/run_apple_runtime_probe.py" --collect-ios-termination "$OUT/runtime.log" \
            --launched-at "$launched_at" || true
    fi
    xcrun simctl uninstall "$SIMULATOR_UDID" "$BUNDLE" >/dev/null 2>&1 || true
    exit "$status"
}
trap cleanup EXIT
codesign --force --sign - "$OUT/Probe.app"
xcrun simctl install "$SIMULATOR_UDID" "$OUT/Probe.app"
directory="$(xcrun simctl get_app_container "$SIMULATOR_UDID" "$BUNDLE" data)/tmp"
[[ "$directory" == /* && -d "$directory" && "$directory" != /tmp ]]
token="$(uuidgen)"
prefix="$directory/hev-$token"
checks=("$OUT/runtime.log" "$directory" "$token")
if [[ "${REQUIRE_IOS_HEV_SESSION_BUFFERS:-0}" == 1 ]]; then checks+=(--sessions); fi
launched_at="$(python3 -c 'import time; print(time.time())')"
SIMCTL_CHILD_HEV_PROBE_ID="$token" \
python3 "$ROOT/tool/run_apple_runtime_probe.py" --timeout 120 --ios-simulator "$SIMULATOR_UDID" -- \
    xcrun simctl launch --console "$SIMULATOR_UDID" "$BUNDLE" 2>&1 | tee "$OUT/runtime.log" |
    while IFS= read -r line; do
        printf '%s\n' "$line"
        if [[ "${line%$'\r'}" == "HEV_OUTPUT_END=$token" ]]; then
            mkdir "$prefix.ack"
        fi
    done
python3 "$ROOT/tool/check_ios_packet_bridge_receipt.py" "${checks[@]}"
