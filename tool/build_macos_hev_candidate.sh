#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT="${1:?Pass a new build directory}"
HEADERS="${2:?Pass the published HEV Headers directory}"
PROFILE_KQUEUE="${3:-}"
R2_UDP=0
if [[ "$PROFILE_KQUEUE" == --r2-udp ]]; then
  PROFILE_KQUEUE=""
  R2_UDP=1
fi
if [[ $# -gt 3 || ( -n "$PROFILE_KQUEUE" && "$PROFILE_KQUEUE" != --profile-kqueue ) ]]; then
  echo 'Usage: build_macos_hev_candidate.sh OUTPUT HEADERS [--profile-kqueue|--r2-udp]' >&2
  exit 2
fi
[[ -f "$HEADERS/module.modulemap" ]] || { echo 'Missing HEV module map' >&2; exit 2; }
mkdir "$OUTPUT"
OUTPUT="$(cd "$OUTPUT" && pwd)"
SOURCE="$OUTPUT/source"
SLICE="$OUTPUT/slice"
PATCHES="$ROOT/third_party/hev-macos-candidate"
HEV_REVISION=00c7eb9ad7ca381b0f1fee880abc1077fe9b93be
CORE_REVISION=ee0f24505d344f14b14624fa2249e6ccfaed138b
TASK_REVISION=8d83bbbf79557138726c8ee5a5fae99cbb978d61
MAILBOX="${FLUTTER_VLESS_MACOS_PACKET_MAILBOX:-0}"
ARCH="$(uname -m)"
case "$ARCH" in arm64|x86_64) ;; *) echo "Unsupported architecture: $ARCH" >&2; exit 2 ;; esac
case "$MAILBOX" in 0|1) ;; *) echo 'The packet mailbox flag must be 0 or 1' >&2; exit 2 ;; esac

if [[ "$R2_UDP" == 1 && "$MAILBOX" != 0 ]]; then
  echo 'The r2 UDP candidate uses the ordinary datagram bridge' >&2
  exit 2
fi

git init -q "$SOURCE"
git -C "$SOURCE" fetch -q --depth=1 https://github.com/heiher/hev-socks5-tunnel.git "$HEV_REVISION"
git -C "$SOURCE" checkout -q --detach FETCH_HEAD
[[ "$(git -C "$SOURCE" rev-parse HEAD)" == "$HEV_REVISION" ]]
git -C "$SOURCE" submodule update --init --recursive
[[ "$(git -C "$SOURCE/src/core" rev-parse HEAD)" == "$CORE_REVISION" ]]
git -C "$SOURCE" apply --check "$PATCHES/hev-tunnel.patch" "$PATCHES/hev-mtu4000-capability.patch" "$PATCHES/hev-stats-atomic.patch"
git -C "$SOURCE/src/core" apply --check "$PATCHES/hev-socks5-core.patch"
git -C "$SOURCE" apply "$PATCHES/hev-tunnel.patch" "$PATCHES/hev-mtu4000-capability.patch" "$PATCHES/hev-stats-atomic.patch"
git -C "$SOURCE/src/core" apply "$PATCHES/hev-socks5-core.patch"
if [[ "$R2_UDP" == 1 ]]; then
  [[ "$(git -C "$SOURCE/third-part/hev-task-system" rev-parse HEAD)" == "$TASK_REVISION" ]]
  git -C "$SOURCE" apply "$PATCHES/hev-session-buffers.patch" "$PATCHES/hev-tcp-nodelay.patch"
  git -C "$SOURCE" apply "$PATCHES/hev-udp-interrupted.patch" "$PATCHES/hev-udp-mapdns.patch"
  bash "$ROOT/tool/fixtures/hev-udp/run.sh" "$SOURCE"
fi
if [[ "$MAILBOX" == 1 ]]; then
  git -C "$SOURCE" apply --check "$PATCHES/hev-packet-mailbox.patch"
  git -C "$SOURCE" apply "$PATCHES/hev-packet-mailbox.patch"
fi
if [[ -n "$PROFILE_KQUEUE" ]]; then
  TASK_SOURCE="$SOURCE/third-part/hev-task-system"
  [[ "$(git -C "$TASK_SOURCE" rev-parse HEAD)" == "$TASK_REVISION" ]]
  git -C "$TASK_SOURCE" apply --check "$PATCHES/hev-task-kqueue-profile.patch"
  git -C "$TASK_SOURCE" apply "$PATCHES/hev-task-kqueue-profile.patch"
fi

mkdir -p "$SLICE/Headers"
make -C "$SOURCE" -j4 PP='xcrun --sdk macosx clang' CC='xcrun --sdk macosx clang' \
  CFLAGS="-arch $ARCH -mmacosx-version-min=12.0" static 2>&1 | tee "$OUTPUT/build.log"
xcrun libtool -static -o "$SLICE/libhev-socks5-tunnel.a" \
  "$SOURCE/bin/libhev-socks5-tunnel.a" \
  "$SOURCE/third-part/lwip/bin/liblwip.a" \
  "$SOURCE/third-part/yaml/bin/libyaml.a" \
  "$SOURCE/third-part/hev-task-system/bin/libhev-task-system.a"
ARCHIVE_ARCH="$(xcrun lipo -archs "$SLICE/libhev-socks5-tunnel.a")"
[[ "$ARCHIVE_ARCH" == "$ARCH" ]] || { echo "Expected $ARCH HEV archive, found $ARCHIVE_ARCH" >&2; exit 1; }
xcrun nm -gjU "$SLICE/libhev-socks5-tunnel.a" | grep -Fx '_hev_socks5_tunnel_flutter_vless_max_mtu' >/dev/null
cp "$SOURCE/src/hev-main.h" "$SLICE/Headers/hev-socks5-tunnel.h"
cp "$HEADERS/module.modulemap" "$SLICE/Headers/module.modulemap"
if [[ "$MAILBOX" == 1 ]]; then
  xcrun nm -gjU "$SLICE/libhev-socks5-tunnel.a" | grep -Fx '_fv_tunnel_main_from_str_with_mailboxes' >/dev/null
  printf '\n#include "fv-packet-mailbox.h"\n' >> "$SLICE/Headers/hev-socks5-tunnel.h"
  cp "$SOURCE/src/fv-packet-mailbox.h" "$SLICE/Headers/"
fi

{
  printf 'HEV %s\n' "$HEV_REVISION"
  git -C "$SOURCE" submodule status --recursive
  xcrun --sdk macosx clang --version
  printf '%s\n' "$ARCHIVE_ARCH"
  shasum -a 256 "$PATCHES/hev-tunnel.patch" "$PATCHES/hev-socks5-core.patch" "$PATCHES/hev-mtu4000-capability.patch" "$PATCHES/hev-stats-atomic.patch" "$SLICE/libhev-socks5-tunnel.a"
  if [[ "$R2_UDP" == 1 ]]; then
    shasum -a 256 "$PATCHES/hev-session-buffers.patch" "$PATCHES/hev-tcp-nodelay.patch" \
      "$PATCHES/hev-udp-interrupted.patch" "$PATCHES/hev-udp-mapdns.patch"
  fi
  if [[ "$MAILBOX" == 1 ]]; then shasum -a 256 "$PATCHES/hev-packet-mailbox.patch"; fi
  if [[ -n "$PROFILE_KQUEUE" ]]; then shasum -a 256 "$PATCHES/hev-task-kqueue-profile.patch"; fi
} > "$OUTPUT/build-info.txt"
