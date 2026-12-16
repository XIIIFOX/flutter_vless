#!/bin/bash
# Test-only, unsigned. Run in a new private directory on macOS, never in the module cache.
set -euo pipefail
out="${1:?specify a new output directory}"
fixture="$(cd "$(dirname "$0")" && pwd -P)"
[[ $# == 1 || $# == 2 ]] || exit 2
channels=0
grouped=0
case ${2:-} in
    "") [[ $# == 1 ]] || exit 2 ;;
    --with-peer|--with-queue|--until-empty) ;;
    --channels) channels=1 ;;
    --grouped|--grouped-pressure) channels=1; grouped=1 ;;
    *) exit 2 ;;
esac
mkdir -m 700 "$out"
out="$(cd "$out" && pwd -P)"
producer="$out/producer"
mkdir "$producer"
git archive 369900f8f02dfcf28a0e7bec67778673638c6387 tool/build_apple_core_preview.sh third_party/xray-{balancer-diagnostics,mobile,native-dns,vpn-routing} | tar -xf - -C "$producer"
cd "$producer"
original="$(cd third_party/xray-mobile && go env GOROOT)"
test "$("$original/bin/go" env GOVERSION)" = go1.27.3
export GOROOT="$out/go"
cp -R "$original" "$GOROOT"
export PATH="$GOROOT/bin:$PATH" GOTOOLCHAIN=local GOWORK=off
f="$GOROOT/src/runtime/cgo/gcc_unix.c"
expected=d0857eeb3d4173371d214b4f603eacea3f9a148665b9125f559cef311e0b2b2c
test "$(shasum -a256 "$f" | cut -d' ' -f1)" = "$expected"
chmod u+w "$f"
python3 - "$f" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
s=p.read_text().replace('#include "libcgo_unix.h"', '''#include "libcgo_unix.h"
#ifdef __APPLE__
#include <TargetConditionals.h>
#include <pthread.h>
#endif''')
for needle in ('setg_gcc = setg;', 'ThreadStart ts;'):
    assert s.count(needle)==1
    s=s.replace(needle,needle+'''
#if defined(__APPLE__) && TARGET_OS_IPHONE
    if (!pthread_main_np()) pthread_setname_np("fv-xray-owner");
#endif''')
p.write_text(s)
PY
test "$(shasum -a256 "$original/src/runtime/cgo/gcc_unix.c" | cut -d' ' -f1)" = "$expected"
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
    case "p1", "p1gc50", "p1gc200":
        runtime.GOMAXPROCS(1)
        if arm == "p1gc50" { debug.SetGCPercent(50) }
        if arm == "p1gc200" { debug.SetGCPercent(200) }
    default: return false
    }
    return true
}
EOF
gofmt -w third_party/xray-mobile/probe_ios.go
bash tool/build_apple_core_preview.sh ios "$out/metrics" --vpn-routing --balancer-diagnostics
xr="$out/metrics/XRay.xcframework/ios-arm64/XRay.framework/XRay"
/usr/bin/strings "$xr" | grep -Fx 'fv-xray-owner' > "$out/marker.txt"
test -s "$out/marker.txt"
shasum -a256 "$xr"

# Optional second SDK. Keep the tagged baseline and the module cache intact.
if [[ $# == 2 ]]; then
    mkdir "$out/peer"
    cp -R "$out/metrics/routing" "$out/peer/"
    cd "$out/peer/routing/mobile"
    go mod edit -replace "github.com/xtls/xray-core=$out/peer/routing/Core"
    test "$(go list -m -f '{{.Replace.Dir}}' github.com/xtls/xray-core)" = "$out/peer/routing/Core"
    python3 -B "$fixture/connected_peer.py" "$out/peer/routing"
    export PATH="$out/metrics/tools:$PATH"
    gomobile bind -tags=flutter_vless_vpn_routing,flutter_vless_darwin_interface_binding,flutter_vless_managed_service_lifetimes,flutter_vless_balancer_diagnostics \
        -target=ios -iosversion=15.0 -ldflags='-s -w -extldflags -lresolv' \
        -o "$out/peer/XRay.xcframework" github.com/EbrahimTahernejad/xray-mobile
    peer="$out/peer/XRay.xcframework/ios-arm64/XRay.framework/XRay"
    /usr/bin/strings "$peer" | grep 'peer_writes' > "$out/peer/marker.txt"
    test -s "$out/peer/marker.txt"
    shasum -a256 "$peer"
fi

if [[ $# == 2 && "$2" != --with-peer ]]; then
    variant="$out/queue"
    if [[ "$2" == --until-empty ]]; then variant="$out/until"; fi
    if [[ "$2" == --channels ]]; then variant="$out/channels"; fi
    if [[ "$2" == --grouped ]]; then variant="$out/grouped"; fi
    if [[ "$2" == --grouped-pressure ]]; then variant="$out/grouped-pressure"; fi
    mkdir "$variant"
    cp -R "$out/peer/routing" "$variant/"
    cd "$variant/routing/mobile"
    go mod edit -replace "github.com/xtls/xray-core=$variant/routing/Core"
    test "$(go list -m -f '{{.Replace.Dir}}' github.com/xtls/xray-core)" = "$variant/routing/Core"
    if [[ $channels == 1 ]]; then
        python3 -B "$fixture/channels_sdk.py" "$variant/routing"
        python3 -B "$fixture/test_channels_host.py" "$variant/routing"
        if [[ $grouped == 1 ]]; then
            python3 -B "$fixture/group_sdk.py" "$variant/routing"
            python3 -B "$fixture/test_udp_group_go.py" "$variant/routing"
            if [[ "$2" == --grouped-pressure ]]; then
                python3 -B "$fixture/ios_pressure_sdk.py" "$variant/routing"
                python3 -B "$fixture/test_udp_group_go.py" "$variant/routing" --ios-pressure
            fi
        fi
    elif [[ "$2" == --until-empty ]]; then
        python3 -B "$fixture/queue_sdk.py" "$variant/routing" --until-empty
    else
        python3 -B "$fixture/queue_sdk.py" "$variant/routing"
    fi
    gomobile bind -tags=flutter_vless_vpn_routing,flutter_vless_darwin_interface_binding,flutter_vless_managed_service_lifetimes,flutter_vless_balancer_diagnostics \
        -target=ios -iosversion=15.0 -ldflags='-s -w -extldflags -lresolv' \
        -o "$variant/XRay.xcframework" github.com/EbrahimTahernejad/xray-mobile
    library="$variant/XRay.xcframework/ios-arm64/XRay.framework/XRay"
    /usr/bin/strings "$library" | grep 'queue_heads' > "$variant/marker.txt"
    test -s "$variant/marker.txt"
    if [[ $channels == 1 ]]; then
        /usr/bin/strings "$library" | grep 'queue_stale' > "$variant/channel-marker.txt"
        test -s "$variant/channel-marker.txt"
    fi
    if [[ $grouped == 1 ]]; then
        /usr/bin/strings "$library" | grep 'group_offered' > "$variant/group-marker.txt"
        test -s "$variant/group-marker.txt"
    fi
    if [[ "$2" == --grouped-pressure ]]; then
        /usr/bin/strings "$library" | grep 'queue_pressure_rejected' > "$variant/pressure-marker.txt"
        test -s "$variant/pressure-marker.txt"
    fi
    shasum -a256 "$library"
fi
