#!/usr/bin/env bash
# Sourced by run_macos_transfer_ab.sh only on a disposable Intel runner.
# One candidate HEV archive for both MTUs isolates packet size from stack size.
set -euo pipefail
[[ "$GITHUB_JOB" == macos-released-default && "$RUNNER_ENVIRONMENT" == github-hosted ]]
[[ "$GITHUB_REF" == refs/heads/fr/macos-connected-progress-cpu && "$(uname -m)" == x86_64 ]]
stages=tool/fixtures/intel_attribution
swift=tool/fixtures/macos_native_tcp_utun_probe.swift
python3 "$stages/test_cpu_replay.py"
python3 "$stages/test_cpu_windows.py"
python3 "$stages/test_mtu_report.py"
python3 "$stages/test_mtu_hev.py"
build_r2
bash tool/apply_macos_hev_udp.sh "$out/base"
cp "$out/base/udp-build-info.txt" "$out/udp-build-info.txt"
python3 "$stages/mtu_hev.py" "$src"
if [[ "$1" == --mtu-batch ]]; then
  python3 "$stages/mtu_batch.py" "$src" "$bridge" "$out/TunnelPacketBridge.swift"
fi
rebuild_hev
python3 "$stages/test_mtu_hev.py" "$slice/libhev-socks5-tunnel.a" | tee "$out/mtu-config.txt"

xcrun swiftc --version > "$out/swift.txt"
shasum -a 256 "$xray/libXRay.a" "$bridge" "$src/src/hev-main.c" "$src/src/hev-config-const.h" >> "$out/inputs.txt"
if [[ "$1" == --mtu-udp ]]; then
  failed=0
  for size in 10 5; do
    UDP_BATCH=$size UDP_TRAINS=1 bash "$stages/mtu_udp.sh" "$slice" "$xray" "$bridge" "$out" || failed=1
  done
  exit "$failed"
fi
echo window-673 > "$out/recovery.txt"
cp "$swift" "$out/original.swift"
trap 'cp "$out/original.swift" "$swift"' EXIT
if [[ "$1" == --mtu-hour ]]; then
  # 5 x 8,234 bytes keeps the UDP payload reservation below the original
  # 10 x 4,234 bytes, and avoids raising the stack floor on every HEV task.
  UDP_BATCH=5 bash "$stages/mtu_udp.sh" "$slice" "$xray" "$bridge" "$out"
  python3 "$stages/cpu_replay.py" "$swift" --mtu-hour
  bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/tcp" "$bridge"
  shasum -a 256 "$swift" "$out/tcp/probe" >> "$out/inputs.txt"
  cp "$out/original.swift" "$swift"
  trap - EXIT
  python3 tool/measure_intel_attribution.py mtu-hour
  exit 0
fi
variants=(4000 8000)
trials=(01-4000 02-8000 03-8000 04-4000)
if [[ "$1" == --mtu-batch ]]; then
  variants=(plain group)
  trials=(01-plain 02-group 03-group 04-plain)
  python3 "$stages/test_mtu_batch.py" "$src" "$slice" "$out/TunnelPacketBridge.swift" "$out/batch-smoke"
  # Separately reproduce the original suffix race and test the proposed
  # per-connection guard in memory, without changing either benchmark arm.
  python3 "$stages/test_mtu_same_pcb.py" "$src" --output "$out/same-pcb.json"
  shasum -a 256 "$out/TunnelPacketBridge.swift" "$src/src/fv-tcp-batch.h" >> "$out/inputs.txt"
fi
for variant in "${variants[@]}"; do
  cp "$out/original.swift" "$swift"
  trial_bridge="$bridge"
  if [[ "$1" == --mtu-batch ]]; then
    # Same five UDP buffers and sender schedule as in the previous hour.
    python3 "$stages/cpu_replay.py" "$swift" --mtu-hour
    if [[ "$variant" == group ]]; then trial_bridge="$out/TunnelPacketBridge.swift"; fi
  else
    python3 "$stages/cpu_replay.py" "$swift" --recovery window-673 --study-mtu "$variant"
  fi
  bash tool/test_macos_packet_bridge.sh "$slice" --compile-native-tcp-utun "$xray" "$out/tcp-$variant" "$trial_bridge"
  shasum -a 256 "$swift" "$out/tcp-$variant/probe" >> "$out/inputs.txt"
done
cp "$out/original.swift" "$swift"
trap - EXIT

# Keep all four legs even if an earlier leg misses a performance threshold.
# A failed worker shutdown or route cleanup stops further runs immediately.
failed=0
for trial in "${trials[@]}"; do
  dir="$out/mtu-$trial/vision-normal"
  python3 tool/measure_intel_attribution.py smoke --study-trial "$trial" || failed=1
  report="$dir/native-tcp-utun.json"
  jq -e '.exact_owned_host_route_restored and .worker_lifecycle_verified and
         .exact_transfer_verified and .vision.verified and .runtime_variant_verified' "$report"
  grep '^FV_ADAPTER_CPU=' "$dir/native-tcp-utun.log" | cut -d= -f2- | jq -s . > "$dir/adapter.json"
  jq -e 'length == 38 and all(.[]; .read_cpu_ms > 0 and .write_cpu_ms > 0)' "$dir/adapter.json"
  python3 tool/check_macos_release_cpu_peaks.py "$report" || failed=1
done
if [[ "$1" == --mtu-batch ]]; then
  UDP_BATCH=5 UDP_TRAINS=1 bash "$stages/mtu_udp.sh" "$slice" "$xray" "$out/TunnelPacketBridge.swift" "$out" || failed=1
else
  bash "$stages/mtu_udp.sh" "$slice" "$xray" "$bridge" "$out"
fi
exit "$failed"
