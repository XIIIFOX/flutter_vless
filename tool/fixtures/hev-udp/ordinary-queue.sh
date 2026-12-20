#!/usr/bin/env bash
# Loopback without a virtual interface or external endpoint. Set IOS_CHANNEL_XRAY
# only for an additional simulator pass with the matched Xray archive.
# For an already booted iOS simulator, set ORDINARY_SIMULATOR_UDID and
# supply its simulator static archive. $2 selects the expected outcome.
# $3 selects the configured MTU (1500 for iOS, 4000 for macOS Release).
# control = no pressure, stall = reproduce old failure, recover = every marker
# after a 350 ms hold, lossless (default) = require the 100 ms reply too.
set -euo pipefail
lib="${1:?pass the static libhev-socks5-tunnel.a}"
mode="${2:-lossless}"
mtu="${3:-1500}"
[[ "$mtu" == 1500 || "$mtu" == 4000 ]]
[[ "$(uname -s)" == Darwin && -f "$lib" && "$#" -le 3 ]]
[[ "$mode" == stall || "$mode" == recover || "$mode" == control || "$mode" == lossless ]]
dir="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -f "$tmp/probe"; rmdir "$tmp"' EXIT
shasum -a 256 "$lib"
cc=(xcrun --sdk macosx clang)
run=("$tmp/probe")
if [[ -n "${ORDINARY_SIMULATOR_UDID:-}" ]]; then
    cc=(xcrun --sdk iphonesimulator clang -target "$(uname -m)-apple-ios15.0-simulator")
    run=(xcrun simctl spawn "$ORDINARY_SIMULATOR_UDID" "$tmp/probe")
fi
libs=("$lib")
if [[ -n "${IOS_CHANNEL_XRAY:-}" ]]; then
    [[ -n "${ORDINARY_SIMULATOR_UDID:-}" && "$mtu" == 1500 && -f "$IOS_CHANNEL_XRAY" ]]
    cc+=(-DFV_CHECK_IOS_CHANNEL)
    libs+=("$IOS_CHANNEL_XRAY" -framework CoreFoundation -framework Foundation
          -framework Security -framework SystemConfiguration -lresolv -lz)
fi
"${cc[@]}" -std=c11 -O2 -Wall -Wextra -Werror "$dir/ordinary-queue.c" "${libs[@]}" -o "$tmp/probe"
status=0
for family in 4 6; do
    # EX_TEMPFAIL (75) flags an invalid hold duration only. The probe still
    # requires all subsequent traffic on both associations on every attempt.
    for attempt in 1 2 3; do
        if "${run[@]}" "$family" "$mode" "$mtu"; then
            break
        else
            rc=$?
        fi
        if [[ "$mode" != lossless || "$rc" != 75 || "$attempt" == 3 ]]; then
            status=$rc
            break
        fi
        echo "Repeating IPv$family after invalid 100 ms hold, attempt $attempt"
    done
done
exit "$status"
