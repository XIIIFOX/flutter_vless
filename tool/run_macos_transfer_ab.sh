#!/usr/bin/env bash
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "${GITHUB_JOB:-}" == macos-released-default && "$(uname -m)" == x86_64 ]]
[[ "$(git -C build/consumer rev-parse HEAD)" == "$CONSUMER" ]]
out="$PWD/build/default-runtime"
source tool/fetch_macos_probe_r2.sh
{ uname -m; sw_vers; xcodebuild -version; sysctl hw.model hw.ncpu hw.memsize; echo "$CONSUMER"; } > "$out/runner.txt"
curl --retry 3 -fsSL https://github.com/XTLS/Xray-core/releases/download/v26.11.9/Xray-macos-64.zip -o "$out/peer.zip"
printf '%s  %s\n' 488963e676e06f5e48547f9dd38116aaca8de4234959b4272ae8f284e658dfd0 "$out/peer.zip" | shasum -a 256 --check
unzip -p "$out/peer.zip" xray > "$out/peer"
chmod 755 "$out/peer"
if [[ "${1:-}" == --prepare-hour ]]; then
  build_r2
  bash tool/apply_macos_hev_udp.sh "$out/base"
  cp "$out/base/udp-build-info.txt" "$out/udp-build-info.txt"
  bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/tcp" "$bridge"
  shasum -a 256 "$out/tcp/probe" >> "$out/inputs.txt"
  exit 0
fi
core_result=0
if [[ "${1:-}" != --prepare-batch-hour ]]; then
  python3 tool/run_macos_xray_only.py "$out" || core_result=$?
fi
build_r2
# Both legs use the same latest UDP handling, including the ungrouped control.
git -C "$src" apply "$PWD"/third_party/hev-macos-candidate/hev-udp-*.patch
batch="$PWD/tool/fixtures/hev-batch"
git -C "$src" apply "$PWD/tool/fixtures/hev_tcp_churn_counters.patch"
git -C "$src" apply "$batch/hev.patch"
rebuild_hev
cp "$bridge" "$out/TunnelPacketBridge.swift"
patch -s "$out/TunnelPacketBridge.swift" < "$batch/swift.patch"
bash "$batch/test-scheduler.sh" "$src" "$slice" "$out/smoke"
bash "$batch/offline-smoke.sh" "$src" "$slice" "$out/TunnelPacketBridge.swift" "$out/smoke"
if [[ "${1:-}" == --prepare-batch-hour ]]; then
  bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/tcp" "$out/TunnelPacketBridge.swift"
  shasum -a 256 "$out/tcp/probe" "$out/TunnelPacketBridge.swift" >> "$out/inputs.txt"
  exit 0
fi
# Same native code. Only the candidate Swift bridge enables grouping on its own fd.
bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/control" "$bridge"
bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/batch" "$out/TunnelPacketBridge.swift"
shasum -a 256 "$out"/{control,batch}/probe >> "$out/inputs.txt"
python3 tool/test_macos_transfer_ab.py "$out"
exit "$core_result"
