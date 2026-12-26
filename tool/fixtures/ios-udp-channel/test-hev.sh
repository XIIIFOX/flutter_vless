#!/usr/bin/env bash
# Run the iOS-mode HEV loop with kqueue and real sockets on a Mac.
set -euo pipefail
dir="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$dir/../../.." && pwd)"
src="$(cd "$1" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
task="$tmp/task"
mkdir "$task"
rsync -a --exclude=build --exclude=bin "$src/third-part/hev-task-system/" "$task/"
make -C "$task" -j4 'CC=xcrun clang' static >/dev/null
core="$src/src/core/src"
lwip="$src/third-part/lwip/src"
cc=(xcrun clang -O2 -ftrivial-auto-var-init=pattern -DFV_CHANNEL_UNIT_TEST
    -I"$src/src" -I"$src/src/misc" -I"$src/src/core/include" -I"$core"
    -I"$src/third-part/yaml/include" -I"$task/include" -I"$task/src"
    -I"$lwip/include" -I"$lwip/ports/include" -I"$root/third_party/xray-ios-udp")
"${cc[@]}" -c "$core/hev-socks5-udp.c" -o "$tmp/udp.o"
"${cc[@]}" -Wl,-dead_strip "$dir/hev.c" "$tmp/udp.o" "$core/hev-socks5-misc.c" \
    "$core/hev-socks5.c" "$src/src/misc/hev-list.c" "$task/bin/libhev-task-system.a" -o "$tmp/check"
python3 -c 'import subprocess,sys;subprocess.run([sys.argv[1]], check=True, timeout=30)' "$tmp/check"
