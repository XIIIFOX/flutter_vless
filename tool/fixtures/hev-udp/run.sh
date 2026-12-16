#!/usr/bin/env bash
set -euo pipefail
src="$(cd "${1:?pass a prepared HEV tree}" && pwd)"
test_dir="$(cd "$(dirname "$0")" && pwd)"
case "$(uname)" in Darwin) ;; *) echo "This test exercises the Darwin recvmsg fallback" >&2; exit 2;;esac
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
task="$src/third-part/hev-task-system"
lwip="$src/third-part/lwip/src"
incs=(-I"$src/src" -I"$src/src/misc" -I"$src/src/core/include" -I"$src/src/core/src" -I"$src/third-part/yaml/include" -I"$task/include" -I"$task/src" -I"$lwip/include" -I"$lwip/ports/include")
cflags=(-ftrivial-auto-var-init=pattern -O2 -g -ffunction-sections -fdata-sections -Drecv=fake_recv -Drecvmsg=fake_recvmsg -Dsendmsg=fake_sendmsg -Dwritev=fake_writev)
if [[ "${2:-}" == --ordinary ]]; then cflags+=(-DTEST_APPLE_UDP_RECOVERY); fi
xcrun clang "${cflags[@]}" "${incs[@]}" -Wl,-dead_strip \
  "$task/src/lib/io/socket/hev-task-io-socket.c" \
  "$src/src/core/src/hev-socks5-udp.c" \
  "$src/src/misc/hev-list.c" "$test_dir/udp-errno-test.c" -o "$tmp/udp-errno-test"
"$tmp/udp-errno-test"
