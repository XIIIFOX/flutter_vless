#!/usr/bin/env bash
# Apply to the prepared, pinned r2 HEV sources. Does not fetch, publish or start a tunnel.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
base="${1:?pass a prepared macOS HEV r2 build directory}"
src="$base/source"
[[ "$(git -C "$src" rev-parse --show-toplevel)" == "$(cd "$src" && pwd -P)" ]]
[[ "$(git -C "$src" rev-parse HEAD)" == 00c7eb9ad7ca381b0f1fee880abc1077fe9b93be ]]
[[ "$(git -C "$src/src/core" rev-parse HEAD)" == ee0f24505d344f14b14624fa2249e6ccfaed138b ]]
inputs="$root/third_party/hev-macos-candidate"
patches=("$inputs/hev-udp-interrupted.patch" "$inputs/hev-udp-mapdns.patch")
git -C "$src" apply --check "${patches[@]}"
git -C "$src" apply "${patches[@]}"
bash "$root/tool/fixtures/hev-udp/run.sh" "$src"
bash "$root/tool/rebuild_macos_hev_slice.sh" "$base"
{
  shasum -a 256 "${patches[@]}" "$base/slice/libhev-socks5-tunnel.a"
} > "$base/udp-build-info.txt"
