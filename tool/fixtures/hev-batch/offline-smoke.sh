#!/usr/bin/env bash
set -euo pipefail
tests="$(cd "$(dirname "$0")" && pwd)"
src="${1:?patched HEV source}"
slice="${2:?HEV slice}"
bridge="${3:?patched TunnelPacketBridge.swift}"
out="${4:?output directory}"
mkdir -p "$out"
xcrun --sdk macosx clang -Wall -Wextra -Werror -I"$src/src" -I"$src/src/misc" -I"$src/src/core/include" \
    -I"$src/third-part/lwip/src/include" -I"$src/third-part/lwip/src/ports/include" \
    -I"$src/third-part/hev-task-system/include" "$tests/batch-smoke.c" \
    "$slice/libhev-socks5-tunnel.a" -lresolv -o "$out/batch-smoke"
"$out/batch-smoke" "$out/group.dat"
xcrun swiftc -O -parse-as-library -I "$slice/Headers" -L "$slice" -lhev-socks5-tunnel -lresolv \
    "$bridge" "$tests/swift-smoke.swift" -o "$out/swift-smoke"
"$out/swift-smoke" "$out/group.dat"
