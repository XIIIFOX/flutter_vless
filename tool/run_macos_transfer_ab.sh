#!/usr/bin/env bash
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "${GITHUB_JOB:-}" == macos-released-default ]]
case "$(uname -m)" in
  x86_64)
    peer_asset=Xray-macos-64.zip
    peer_digest=488963e676e06f5e48547f9dd38116aaca8de4234959b4272ae8f284e658dfd0 ;;
  arm64)
    [[ "${1:-}" == --memory-hour ]]
    peer_asset=Xray-macos-arm64-v8a.zip
    peer_digest=233f0c66681cd0726f81a6b2b6ed6a5710869e312047b522e46ed53035bebd26 ;;
  *) exit 2 ;;
esac
[[ "$(git -C build/consumer rev-parse HEAD)" == "$CONSUMER" ]]
out="$PWD/build/default-runtime"
source tool/fetch_macos_probe_r2.sh
{ uname -m; sw_vers; xcodebuild -version; sysctl hw.model hw.ncpu hw.memsize; echo "$CONSUMER"; } > "$out/runner.txt"
curl --retry 3 -fsSL "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/$peer_asset" -o "$out/peer.zip"
printf '%s  %s\n' "$peer_digest" "$out/peer.zip" | shasum -a 256 --check
unzip -p "$out/peer.zip" xray > "$out/peer"
chmod 755 "$out/peer"
if [[ "${1:-}" == --mtu-study || "${1:-}" == --mtu-hour || "${1:-}" == --mtu-udp || "${1:-}" == --mtu-batch ]]; then
  source tool/fixtures/intel_attribution/mtu_study.sh
  exit 0
fi
if [[ "${1:-}" == --cpu-replay || "${1:-}" == --published-hour || "${1:-}" == --memory-hour ]]; then
  # Keep both published libraries and the consumer bridge byte-for-byte intact.
  stages=tool/fixtures/intel_attribution
  swift=tool/fixtures/macos_native_tcp_utun_probe.swift
  python3 "$stages/test_cpu_replay.py"
  python3 "$stages/test_cpu_windows.py"
  python3 "$stages/test_memory_hour.py"
  if [[ "$1" == --memory-hour ]]; then
    if [[ "$(uname -m)" == x86_64 ]]; then
      # Short A/B trials only. Compile the original synchronous walk with the
      # same clocks, libraries and flags as the hour.
      cp "$swift" "$out/unmodified.swift"
      python3 "$stages/memory_hour.py" "$swift" --synchronous
      bash tool/test_macos_packet_bridge.sh "$hev" --compile-native-tcp-utun "$xray" "$out/sync" "$bridge"
      shasum -a 256 "$swift" "$out/sync/probe" > "$out/synchronous-inputs.txt"
      mv "$out/unmodified.swift" "$swift"
    fi
    python3 "$stages/memory_hour.py" "$swift"
  elif [[ "$1" == --published-hour ]]; then
    python3 "$stages/cpu_replay.py" "$swift" --uniform-hour
  else
    python3 "$stages/cpu_replay.py" "$swift" --recovery "${INTEL_CPU_RECOVERY:-window-368}"
    echo "${INTEL_CPU_RECOVERY:-window-368}" > "$out/recovery.txt"
  fi
  bash tool/test_macos_packet_bridge.sh "$hev" --compile-native-tcp-utun "$xray" "$out/tcp" "$bridge"
  shasum -a 256 "$hev/libhev-socks5-tunnel.a" "$xray/libXRay.a" "$bridge" "$swift" "$out/tcp/probe" >> "$out/inputs.txt"
  exit 0
fi
if [[ "${1:-}" == --prepare-hour ]]; then
  build_r2
  bash tool/apply_macos_hev_udp.sh "$out/base"
  cp "$out/base/udp-build-info.txt" "$out/udp-build-info.txt"
  bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/tcp" "$bridge"
  shasum -a 256 "$out/tcp/probe" >> "$out/inputs.txt"
  exit 0
fi
measure=0
if [[ "${1:-}" == --paired-control || "${1:-}" == --paired-batch || "${1:-}" == --paired-steady || "${1:-}" == --paired-burst || "${1:-}" == --paired-reconnect ]]; then
  measure=1
  stages=tool/fixtures/intel_attribution
  if [[ "$1" != --paired-control && "$1" != --paired-batch ]]; then
    python3 "$stages/test_block_probe.py"
    python3 "$stages/test_block_report.py"
  fi
  git apply "$stages/stages.patch"
  swift=tool/fixtures/macos_native_tcp_utun_probe.swift
  python3 "$stages/test_utun_stages.py" "$swift"
fi
core_result=0
if [[ "$measure" == 0 && "${1:-}" != --prepare-batch-hour ]]; then
  python3 tool/run_macos_xray_only.py "$out" || core_result=$?
fi
build_r2
# Both legs use the same latest UDP handling, including the ungrouped control.
git -C "$src" apply "$PWD"/third_party/hev-macos-candidate/hev-udp-*.patch
if [[ "${1:-}" == --paired-control || "${1:-}" == --paired-steady || "${1:-}" == --paired-burst || "${1:-}" == --paired-reconnect ]]; then
  python3 "$stages/instrument.py" "$src" "$swift"
  if [[ "${1:-}" != --paired-control ]]; then
    burst=1
    if [[ "$1" == --paired-burst ]]; then burst=16; fi
    cp "$bridge" "$out/TunnelPacketBridge.swift"
    bridge="$out/TunnelPacketBridge.swift"
    python3 "$stages/ack_hooks.py" "$src" "$bridge"
    python3 "$stages/test_ack_hooks.py" "$src"
    python3 "$stages/block_probe.py" "$src" "$swift" "$burst"
    python3 "$stages/socket_clock.py" "$swift"
    if [[ "${INTERIOR_PACING:-}" == workers ]]; then
      python3 "$stages/worker_clock.py" "$bridge" "$swift" "$src"
    fi
    if [[ "$1" == --paired-reconnect ]]; then python3 "$stages/reconnect_probe.py" "$swift" "${INTERIOR_PACING:-reconnect}"; fi
    shasum -a 256 "$bridge" >> "$out/inputs.txt"
  fi
  rebuild_hev
  bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/tcp" "$bridge"
  shasum -a 256 "$out/tcp/probe" "$swift" >> "$out/inputs.txt"
  exit 0
fi
batch="$PWD/tool/fixtures/hev-batch"
git -C "$src" apply "$PWD/tool/fixtures/hev_tcp_churn_counters.patch"
git -C "$src" apply "$batch/hev.patch"
if [[ "$measure" == 1 ]]; then python3 "$stages/instrument.py" "$src" "$swift"; fi
rebuild_hev
cp "$bridge" "$out/TunnelPacketBridge.swift"
patch -s "$out/TunnelPacketBridge.swift" < "$batch/swift.patch"
bash "$batch/test-scheduler.sh" "$src" "$slice" "$out/smoke"
bash "$batch/offline-smoke.sh" "$src" "$slice" "$out/TunnelPacketBridge.swift" "$out/smoke"
if [[ "$measure" == 1 || "${1:-}" == --prepare-batch-hour ]]; then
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
