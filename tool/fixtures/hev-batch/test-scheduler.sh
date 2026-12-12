#!/usr/bin/env bash
set -euo pipefail
tests="$(cd "$(dirname "$0")" && pwd)"
src="${1:?patched HEV source}"
slice="${2:?HEV slice}"
out="${3:?output directory}"
mkdir -p "$out"
xcrun --sdk macosx clang -Wall -Wextra -Werror -I"$src/src" -I"$src/src/misc" -I"$src/src/core/include" \
    -I"$src/third-part/lwip/src/include" -I"$src/third-part/lwip/src/ports/include" \
    -I"$src/third-part/hev-task-system/include" "$tests/retry-scheduler-smoke.c" \
    "$slice/libhev-socks5-tunnel.a" -lresolv -o "$out/retry-scheduler-smoke"
python3 -c 'import subprocess,sys; subprocess.run([sys.argv[1]], check=True, timeout=10)' "$out/retry-scheduler-smoke"
