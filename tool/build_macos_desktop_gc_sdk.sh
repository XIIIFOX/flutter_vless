#!/usr/bin/env bash
# Build the desktop SDK, optionally reproducing Example 131's smaller budget.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
producer_checkout="${1:?Pass the pinned Apple SDK producer checkout}"
output="${2:?Pass a new output directory}"
shift 2
metrics_enabled=0
desktop_budget=192
for option in "$@"; do
    case "$option" in
        --runtime-metrics) metrics_enabled=1 ;;
        --experimental-192) desktop_budget=192 ;;
        --baseline-96) desktop_budget=96 ;;
        *) echo "Unknown option: $option" >&2; exit 2 ;;
    esac
done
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
    "$root/third_party/xray-mobile/desktop_vpn_memory_test.go" \
    "$output/producer/third_party/xray-mobile/"
if [[ "$desktop_budget" == 96 ]]; then
    # Rebuild the historical control only in the isolated producer checkout.
    python3 - "$output/producer/third_party/xray-mobile/desktop_vpn_memory.go" <<'PYTHON'
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text()
for before, after in (
    ('const desktopVPNMemoryLimitBytes = 192 * 1024 * 1024',
     'const desktopVPNMemoryLimitBytes = 96 * 1024 * 1024'),
    ('const desktopVPNAdaptiveMemory = true', 'const desktopVPNAdaptiveMemory = false'),
):
    if source.count(before) != 1:
        raise SystemExit('Expected the adaptive 192 MiB desktop policy')
    source = source.replace(before, after)
path.write_text(source)
PYTHON
fi
if [[ "$metrics_enabled" == 1 ]]; then
    cp "$root/third_party/xray-mobile/desktop_vpn_metrics.go" \
        "$root/third_party/xray-mobile/desktop_vpn_metrics_test.go" \
        "$output/producer/third_party/xray-mobile/"
fi
bash "$output/producer/tool/build_apple_core_preview.sh" macos "$output/sdk" --vpn-routing

if [[ "$metrics_enabled" == 1 ]]; then
    metrics_define=FLVLESS_VERIFY_RUNTIME_METRICS
    (
        cd "$output/sdk/routing/mobile"
        GOWORK=off go test -mod=readonly -tags flutter_vless_vpn_routing,flutter_vless_darwin_interface_binding,flutter_vless_managed_service_lifetimes \
            -run '^TestDesktop(VPNRuntimeMetrics|MemoryBudgetTransitions|MemoryRuntimeMetrics)$' -count=1 -v
    ) | tee "$output/verify-metrics-go.log"
else
    metrics_define=FLVLESS_VERIFY_POLICY_ONLY
fi

slice="$output/sdk/XRay.xcframework/macos-arm64_x86_64"
arch="$(uname -m)"
for required_arch in arm64 x86_64; do
    lipo "$slice/libXRay.a" -verify_arch "$required_arch"
done
xcrun clang -D"$metrics_define" -DFLVLESS_DESKTOP_BUDGET_MIB="$desktop_budget" -arch "$arch" -mmacosx-version-min=13.0 -fobjc-arc -fmodules \
    -fmodules-cache-path="$output/clang-cache" -I "$slice/Headers" \
    "$root/tool/fixtures/macos_xray_gc_policy_probe.m" \
    "$root/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_core_compat/DesktopMemoryPolicy.m" \
    "$slice/libXRay.a" -Wl,-dead_strip \
    -framework Foundation -lresolv -o "$output/verify-policy"
"$output/verify-policy" | tee "$output/verify-policy.log"

{
    printf 'producer=%s\n' "$producer_revision"
    printf 'host_arch=%s\n' "$arch"
    printf 'go=%s\n' "$(go env GOVERSION)"
    printf 'desktop_budget_mib=%s\n' "$desktop_budget"
    printf 'runtime_metrics=%s\n' "$metrics_enabled"
    printf 'sdk_archs=%s\n' "$(lipo -archs "$slice/libXRay.a")"
    printf 'sdk_sha256=%s\n' "$(shasum -a 256 "$slice/libXRay.a" | cut -d ' ' -f 1)"
} | tee "$output/sdk-provenance.txt"
