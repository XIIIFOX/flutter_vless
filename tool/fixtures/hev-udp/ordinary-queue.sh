#!/usr/bin/env bash
# Loopback on macOS, with no Xray, virtual interface or external endpoint.
# For an already booted iOS simulator, set ORDINARY_SIMULATOR_UDID and
# supply its simulator static archive. $2 selects the expected outcome.
# control = no pressure, stall = reproduce old failure, recover (default) =
# every marker after a 350 ms drain, lossless = require the 100 ms reply too.
set -euo pipefail
lib="${1:?pass the static libhev-socks5-tunnel.a}"
mode="${2:-lossless}"
[[ "$(uname -s)" == Darwin && -f "$lib" && "$#" -le 2 ]]
[[ "$mode" == stall || "$mode" == recover || "$mode" == control || "$mode" == lossless ]]
dir="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
cleanup() {
    if [[ -f "$tmp/probe" ]]; then unlink "$tmp/probe"; fi
    rmdir "$tmp"
}
trap cleanup EXIT
shasum -a 256 "$lib"
cc=(xcrun --sdk macosx clang)
run=("$tmp/probe")
if [[ -n "${ORDINARY_SIMULATOR_UDID:-}" ]]; then
    cc=(xcrun --sdk iphonesimulator clang -target "$(uname -m)-apple-ios15.0-simulator")
    run=(xcrun simctl spawn "$ORDINARY_SIMULATOR_UDID" "$tmp/probe")
fi
"${cc[@]}" -std=c11 -O2 -Wall -Wextra -Werror "$dir/ordinary-queue.c" "$lib" -o "$tmp/probe"
status=0
for family in 4 6; do
    "${run[@]}" "$family" "$mode" || status=$?
done
exit "$status"
