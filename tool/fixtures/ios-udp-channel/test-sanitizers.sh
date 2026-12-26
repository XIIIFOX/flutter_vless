#!/usr/bin/env bash
set -euo pipefail
dir="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$dir/../../.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
for sanitizer in address,undefined thread; do
    xcrun clang -O1 -g -fno-omit-frame-pointer -Wall -Wextra -Werror -pthread \
        -fsanitize="$sanitizer" -I"$root/third_party/xray-ios-udp" "$dir/registry.c" -o "$tmp/registry"
    echo "Darwin UDP registry ($sanitizer)"
    UBSAN_OPTIONS=halt_on_error=1 TSAN_OPTIONS=halt_on_error=1 \
        python3 -c 'import subprocess,sys;subprocess.run([sys.argv[1]], check=True, timeout=60)' "$tmp/registry"
done
