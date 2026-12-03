#!/usr/bin/env bash
# Build the same routing-enabled Xray SDK as macOS Example 131 for a local comparison.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
producer_checkout="${1:?Pass the pinned Apple SDK producer checkout}"
output="${2:?Pass a new output directory}"
metrics_option="${3:-}"
if [[ "$#" -gt 3 || ( -n "$metrics_option" && "$metrics_option" != --runtime-metrics ) ]]; then
    echo 'Usage: build_macos_desktop_gc_sdk.sh PRODUCER OUTPUT [--runtime-metrics]' >&2
    exit 2
fi
producer_revision=a56429a73d0229ffd5ac5223bfabdcd6a7c19724

test "$(git -C "$producer_checkout" rev-parse HEAD)" = "$producer_revision"
test "$(go env GOVERSION)" = go1.27.3
mkdir -p "$(dirname "$output")"
mkdir "$output"
output="$(cd "$output" && pwd)"

mkdir "$output/producer"
git -C "$producer_checkout" archive "$producer_revision" -- \
    third_party/xray-mobile third_party/xray-vpn-routing third_party/xray-native-dns \
    tool/build_apple_core_preview.sh | tar -x -C "$output/producer"
cp "$root/third_party/xray-mobile/desktop_vpn_memory.go" \
    "$output/producer/third_party/xray-mobile/desktop_vpn_memory.go"
if [[ -n "$metrics_option" ]]; then
    cp "$root/third_party/xray-mobile/desktop_vpn_metrics.go" \
        "$root/third_party/xray-mobile/desktop_vpn_metrics_test.go" \
        "$output/producer/third_party/xray-mobile/"
fi
bash "$output/producer/tool/build_apple_core_preview.sh" macos "$output/sdk" --vpn-routing

if [[ -n "$metrics_option" ]]; then
    metrics_define=FLVLESS_VERIFY_RUNTIME_METRICS
    (
        cd "$output/sdk/routing/mobile"
        GOWORK=off go test -mod=readonly -tags flutter_vless_vpn_routing,flutter_vless_darwin_interface_binding,flutter_vless_managed_service_lifetimes \
            -run '^TestDesktopVPNRuntimeMetrics$' -count=1 -v
    ) | tee "$output/verify-metrics-go.log"
else
    metrics_define=FLVLESS_VERIFY_POLICY_ONLY
fi

slice="$output/sdk/XRay.xcframework/macos-arm64_x86_64"
arch="$(uname -m)"
for required_arch in arm64 x86_64; do
    lipo "$slice/libXRay.a" -verify_arch "$required_arch"
done
xcrun clang -D"$metrics_define" -arch "$arch" -mmacosx-version-min=13.0 -fobjc-arc -fmodules \
    -fmodules-cache-path="$output/clang-cache" -I "$slice/Headers" \
    "$root/tool/fixtures/macos_xray_gc_policy_probe.m" "$slice/libXRay.a" \
    -framework Foundation -lresolv -o "$output/verify-policy"
"$output/verify-policy" | tee "$output/verify-policy.log"

{
    printf 'producer=%s\n' "$producer_revision"
    printf 'host_arch=%s\n' "$arch"
    printf 'go=%s\n' "$(go env GOVERSION)"
    printf 'sdk_archs=%s\n' "$(lipo -archs "$slice/libXRay.a")"
    printf 'sdk_sha256=%s\n' "$(shasum -a 256 "$slice/libXRay.a" | cut -d ' ' -f 1)"
} | tee "$output/sdk-provenance.txt"
