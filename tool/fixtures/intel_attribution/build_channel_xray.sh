#!/bin/bash
# Unsigned diagnostic A/B. The caller must launch a fresh process for each
# FV_MAC_CHANNELS=0/1 arm. The compilation limits are local to this script.
# Usage: bash build_channel_xray.sh build/mac-channel-producer build/mac-channel-sdk
set -euo pipefail
umask 077
[[ $# == 2 && "$(uname -s)" == Darwin ]] || { echo "Expected PRODUCER_REPOSITORY NEW_OUTPUT on macOS" >&2; exit 2; }
here="$(cd "$(dirname "$0")" && pwd -P)"
producer="$(cd "$1" && pwd -P)"
pin=369900f8f02dfcf28a0e7bec67778673638c6387
export GIT_NO_REPLACE_OBJECTS=1
test "$(git -C "$producer" rev-parse --verify "${pin}^{commit}")" = "$pin"
mkdir -m 700 "$2"
out="$(cd "$2" && pwd -P)"
mkdir "$out/producer" "$out/home" "$out/tmp"
git -C "$producer" archive "$pin" tool/build_apple_core_preview.sh \
    third_party/xray-{balancer-diagnostics,mobile,native-dns,vpn-routing} | tar -xf - -C "$out/producer"

# Avoid the developer's Go environment, build caches and Xcode module cache.
export HOME="$out/home" TMPDIR="$out/tmp/" CLANG_MODULE_CACHE_PATH="$out/clang-cache"
export GOPATH="$out/gopath" GOMODCACHE="$out/modules" GOCACHE="$out/cache"
export GOTOOLCHAIN=local GOWORK=off GOENV=off GOTELEMETRY=off GOFLAGS=-p=2 GOMAXPROCS=2
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONOPTIMIZE GOOS GOARCH GOGC GOMEMLIMIT FV_MAC_CHANNELS
cd "$out/producer"
test "$(go env GOVERSION)" = go1.27.3 || { echo 'Go 1.27.3 is required' >&2; exit 2; }
export FV_CHANNEL_PATCH="$here/build_channel_xray.py"
python3 -B "$FV_CHANNEL_PATCH" prepare "$out"
bash tool/build_apple_core_preview.sh macos "$out" --vpn-routing --balancer-diagnostics
python3 -B "$FV_CHANNEL_PATCH" verify "$out"
shasum -a 256 "$out/libXRay.a" "$out/Headers/XRay.objc.h"
