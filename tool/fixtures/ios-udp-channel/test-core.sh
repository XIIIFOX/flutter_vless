#!/usr/bin/env bash
# Pass the post-build Core-classic directory from ios/build_xray_ios.sh.
# Never add tests to the measured SDK or the read-only Go module cache.
set -euo pipefail
export GOTOOLCHAIN="${GOTOOLCHAIN:-go1.27.3}"
dir="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$dir/../../.." && pwd)"
src="$(cd "$1" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cmp "$root/third_party/xray-ios-udp/flv_udp_receiver.h" "$src/proxy/socks/flv_udp_receiver.h"
for part in channel.go channel.c group.go; do
    cmp "$root/third_party/xray-ios-udp/$part" "$src/proxy/socks/flutter_vless_${part%.*}_darwin.${part##*.}"
done
cp -R "$src" "$tmp/Core"
# Intercept only failed head writes in this copy. All successful sends
# still go through the ordinary Darwin UDP socket.
cp "$dir/socket-faults.h" "$tmp/Core/proxy/socks/"
{ echo '#include "socket-faults.h"'; cat "$src/proxy/socks/flutter_vless_channel_darwin.c"; } \
    > "$tmp/Core/proxy/socks/flutter_vless_channel_darwin.c"
for file in "$dir"/*.go.in; do
    cp "$file" "$tmp/Core/proxy/socks/ios_test_$(basename "$file" .in)"
done
cd "$tmp/Core"
CGO_ENABLED=1 go test -mod=readonly -race -p 4 -timeout 120s -count="${COUNT:-1}" -v ./proxy/socks ./transport/internet/udp
