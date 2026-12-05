#!/usr/bin/env bash
# Build and test a standalone SDK on loopback. Nothing is installed or signed.
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fixture="$repo/tool/fixtures/macos_desktop_retention"
python="${FLUTTER_VLESS_RETENTION_PYTHON:-python3}"
help() {
    cat <<'HELP'
Usage:
  tool/test_macos_desktop_retention.sh build PINNED_APPLE_PRODUCER NEW_WORK_DIR
  tool/test_macos_desktop_retention.sh short WORK_DIR PINNED_XRAY_PEER
  tool/test_macos_desktop_retention.sh long WORK_DIR PINNED_XRAY_PEER

A TLS 1.3 Python is required. Set FLUTTER_VLESS_RETENTION_PYTHON if needed.
Build uses the existing Go 1.27.3 toolchain and the repository's pinned Apple SDK producer.
HELP
}
if [[ "$#" != 3 ]]; then help; exit 2; fi
if [[ "$(uname -s)" != Darwin ]]; then echo 'This fixture requires macOS.' >&2; exit 2; fi

case "$1" in
    build)
        producer="$(cd "$2" && pwd)"
        pin=a56429a73d0229ffd5ac5223bfabdcd6a7c19724
        test "$(git -C "$producer" rev-parse HEAD)" = "$pin"
        toolchain="$(GOTOOLCHAIN=go1.27.3 go env GOROOT)"
        export PATH="$toolchain/bin:$PATH"
        test "$(go env GOVERSION)" = go1.27.3
        mkdir "$3"
        out="$(cd "$3" && pwd)"
        mkdir "$out/producer"
        git -C "$producer" archive "$pin" -- third_party/xray-mobile third_party/xray-vpn-routing \
            third_party/xray-native-dns tool/build_apple_core_preview.sh | tar -x -C "$out/producer"
        cp "$repo/third_party/xray-mobile/desktop_vpn_memory.go" \
            "$repo/third_party/xray-mobile/desktop_vpn_metrics.go" \
            "$fixture/desktop_retention_fixture.go" "$out/producer/third_party/xray-mobile/"
        bash "$out/producer/tool/build_apple_core_preview.sh" macos "$out/sdk" --vpn-routing
        slice="$out/sdk/XRay.xcframework/macos-arm64_x86_64"
        compat="$repo/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_core_compat/DesktopMemoryPolicy.m"
        xcrun clang -O2 -mmacosx-version-min=13.0 -fobjc-arc -fmodules -I "$slice/Headers" \
            "$fixture/pressure_client.m" "$compat" "$slice/libXRay.a" \
            -Wl,-dead_strip -framework Foundation -lresolv -o "$out/pressure-client"
        "$out/pressure-client" version
        ;;
    short|long)
        phase="$1"
        out="$(cd "$2" && pwd)"
        peer="$3"
        test -x "$out/pressure-client"
        test -x "$peer"
        test ! -e "$out/$phase"
        test ! -e "$out/$phase-summary.json"
        "$python" -c 'import ssl; assert ssl.HAS_TLSv1_3, "This fixture needs TLS 1.3"'
        export PYTHONUNBUFFERED=1
        status=0
        "$python" "$repo/tool/measure_macos_xray_gc.py" --xray "$peer" --client-xray "$out/pressure-client" \
            --retention-fixture "$phase" --transport vless-raw-reality-vision --heap-domains 480000 \
            --gomaxprocs 4 --output "$out/$phase" || status=$?
        if [[ -s "$out/$phase/report.json" ]]; then
            "$python" "$repo/tool/summarize_macos_desktop_retention.py" \
                --run-dir "$out/$phase" --mode "$phase" --output "$out/$phase-summary.json" || status=$?
        fi
        exit "$status"
        ;;
    *) help; exit 2 ;;
esac
