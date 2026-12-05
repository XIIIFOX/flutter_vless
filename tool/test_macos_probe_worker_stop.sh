#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
output="$(mktemp -d "${TMPDIR:-/tmp}/flutter-vless-worker-stop.XXXXXXXX")"
trap 'rm -rf "$output"' EXIT
xcrun swiftc -O -strict-concurrency=complete -warnings-as-errors -parse-as-library \
  "$root/tool/fixtures/macos_probe_worker_stop.swift" \
  "$root/tool/fixtures/macos_probe_worker_stop_test.swift" -o "$output/test"
"$output/test"
