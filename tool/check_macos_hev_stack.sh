#!/usr/bin/env bash
# Audit the forwarding and SOCKS client stack frames in a built macOS HEV slice.
set -euo pipefail

[[ $# == 1 ]] || { echo 'Usage: check_macos_hev_stack.sh BUILD_DIRECTORY' >&2; exit 2; }
build="$(cd "$1" && pwd)"
archive="$build/slice/libhev-socks5-tunnel.a"
architecture="$(xcrun lipo -archs "$archive")"
case "$architecture" in arm64|x86_64) ;; *) echo "Expected a thin macOS archive" >&2; exit 1 ;; esac

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
cd "$build/source"

includes=(-Isrc -Isrc/misc -Isrc/core/include -Ithird-part/yaml/include
          -Ithird-part/wintun/include -Ithird-part/lwip/src/include
          -Ithird-part/lwip/src/ports/include -Ithird-part/hev-task-system/include)
for unit in hev-socks5-session-tcp hev-socks5-session-udp core/src/hev-socks5-client; do
  name="${unit##*/}"
  # Match the producer's object to the final library before checking that object.
  xcrun ar -p "$archive" "$name.o" | cmp - "build/$unit.o"
  xcrun nm -u "build/$unit.o" > "$scratch/$name.symbols"
  if grep -Fq 'chkstk_darwin' "$scratch/$name.symbols"; then
    echo "Unexpected dynamic or large stack frame in $name.o" >&2
    exit 1
  fi

  xcrun --sdk macosx clang -arch "$architecture" -mmacosx-version-min=12.0 -O3 \
    -DENABLE_LIBRARY -Wall -Werror -Wvla -Wframe-larger-than=2048 -fstack-usage \
    "${includes[@]}" -c "src/$unit.c" -o "$scratch/$name.o"
  # Stack usage is per function. Keep guard page and normal compiler probes enabled.
  awk -F '\t' -v label="$name" '
    NF != 3 || $2 !~ /^[0-9]+$/ || $2 > 2048 || $3 != "static" { bad = 1 }
    $2 + 0 > maximum { maximum = $2 + 0 }
    END {
      if (!NR || bad) exit 1
      printf "%s maximum static frame %d bytes\n", label, maximum
    }
  ' "$scratch/$name.su"
done
echo 'PASS bounded HEV session stack'
