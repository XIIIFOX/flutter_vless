#!/usr/bin/env bash
# Maintainer build from the repository root. Rebuild the four AAR worker inputs.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
export ANDROID_NDK_HOME="${ANDROID_NDK_HOME:-${ANDROID_HOME:-$HOME/Library/Android/sdk}/ndk/28.2.13676358}"
exec python3 -B "$root/third_party/tun2socks-native/android/build.py" "$@"
