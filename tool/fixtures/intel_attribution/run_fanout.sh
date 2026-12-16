#!/usr/bin/env bash
# Isolated processes, owned loopback endpoints, no installed extension.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "$GITHUB_JOB" == macos-released-default && "$RUNNER_OS" == macOS ]]
[[ "$GITHUB_REF" == refs/heads/fr/macos-connected-progress-cpu ]]
[[ "$(git -C build/consumer rev-parse HEAD)" == "$CONSUMER" ]]
if [[ "${FV_QUEUE_RELIEF:-disabled}" == credit-abba-ipv4 ]]; then
  [[ "${FV_UDP_CHANNELS:-false}" == true && "${FV_SENDER_SLICES:-false}" == true && "${FV_CHANNEL_PROCS:-false}" == false ]]
fi
if [[ "${FV_UDP_NATIVE_WAIT:-false}" == true ]]; then
  [[ "$SCOPE" == macos-udp-fanout-spike ]]
fi
if [[ "${FV_UDP_CHANNELS:-false}" == true ]]; then
  [[ "$SCOPE" == macos-udp-fanout-spike && "${FV_UDP_NATIVE_WAIT:-false}" == false ]]
fi
if [[ "${FV_SENDER_SLICES:-false}" == true ]]; then
  [[ "${FV_SENDER_TRACE:-false}" == true && ( "${FV_UDP_NATIVE_WAIT:-false}" == true || "${FV_UDP_CHANNELS:-false}" == true ) ]]
fi
case "$SCOPE" in
  macos-udp-fanout-smoke) duration=15 ;;
  macos-udp-fanout-cost|macos-udp-fanout-video|macos-udp-fanout-procs|macos-udp-fanout-buffer|macos-udp-fanout-drain|macos-udp-fanout-recovery|macos-udp-fanout-spike) duration=0 ;;
  macos-udp-fanout) duration=300 ;;
  *) exit 2 ;;
esac
out="$PWD/build/default-runtime"
stages=tool/fixtures/intel_attribution
source tool/fetch_macos_probe_r2.sh
{ uname -m; sw_vers; xcodebuild -version; sysctl hw.model hw.ncpu hw.memsize; echo "$CONSUMER"; } > "$out/runner.txt"
python3 "$stages/test_fanout_report.py"
if [[ "$duration" == 0 ]]; then
  # Only the drain experiment rebuilds HEV here. All other cases link both releases.
  if [[ "$SCOPE" == macos-udp-fanout-drain || "$SCOPE" == macos-udp-fanout-recovery || "$SCOPE" == macos-udp-fanout-spike ]]; then
    report=udp_video
    experiment=--drain
    flags=(-D FV_VIDEO_DRAIN)
    if [[ "$SCOPE" == macos-udp-fanout-recovery || "$SCOPE" == macos-udp-fanout-spike ]]; then
      experiment=--recovery
      flags+=(-D FV_VIDEO_RECOVERY)
    fi
    if [[ "$SCOPE" == macos-udp-fanout-spike ]]; then
      flags+=(-D FV_SPIKE)
      if [[ "${FV_SENDER_TRACE:-false}" == true ]]; then
        [[ "${FV_UDP_NATIVE_WAIT:-false}" == true || "${FV_UDP_CHANNELS:-false}" == true ]]
        flags+=(-D FV_SENDER_TRACE)
        python3 -B "$stages/test_sender_trace.py"
        case "${FV_QUEUE_RELIEF:-disabled}" in
          credit-hour-ipv[46]|credit-pilot-ipv[46]|credit-hour-gather-ipv[46]|credit-pilot-gather-ipv[46]|credit-hour-extended-ipv[46]|credit-pilot-extended-ipv[46]|credit-pilot-fifo-ipv[46]|credit-hour-fifo-ipv[46]|credit-pilot-fifo-reserve-ipv[46]|credit-hour-fifo-reserve-ipv[46]|credit-abba-ipv4)
            [[ "${FV_UDP_CHANNELS:-false}" == true && "${FV_SENDER_SLICES:-false}" == true && "${FV_CHANNEL_PROCS:-false}" == false ]]
            flags+=(-D FV_UDP_SOAK)
            python3 -B "$stages/test_udp_soak.py"
            ;;
        esac
      fi
      python3 "$stages/test_udp_spike.py"
      xcrun clang -O2 -Wall -Wextra -Werror -Wno-unused-function -DFV_SPIKE "$stages/host_control.m" \
        -framework Foundation -o "$out/host-control"
    fi
    python3 "$stages/udp_video.py" "$out" --generate --drain
  elif [[ "$SCOPE" != macos-udp-fanout-video && "$SCOPE" != macos-udp-fanout-buffer ]]; then
    report=udp_cost
    python3 "$stages/mtu_fanout.py" tool/fixtures/macos_embedded_udp_probe.swift "$out/Fanout.swift" 10
    python3 "$stages/udp_split.py" "$out/Fanout.swift" "$out/Cost.swift"
  else
    report=udp_video
    if [[ "$SCOPE" == macos-udp-fanout-buffer ]]; then
      python3 "$stages/udp_video.py" "$out" --generate --buffers
    else
      python3 "$stages/udp_video.py" "$out" --generate
    fi
  fi
  python3 "$stages/test_$report.py"
  python3 "$stages/udp_flow_clock.py" tool/fixtures/macos_packet_bridge_probe.swift "$out/BridgeProbe.swift"
  compile_probe() {
    local library="$1" binary="$2"
    shift 2
    xcrun swiftc -O -parse-as-library "$@" \
      -I "$library/Headers" -L "$library" -lhev-socks5-tunnel \
      -D MACOS_HEV_XRAY -D MACOS_HEV_DESKTOP_MEMORY -D MACOS_HEV_EMBEDDED_UDP_PROBE -D FV_UDP_COST \
      -I packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/CXRay/include \
      -lresolv "$xray/libXRay.a" "$bridge" "$out/BridgeProbe.swift" "$out/Cost.swift" -o "$out/$binary"
    shasum -a 256 "$library/libhev-socks5-tunnel.a" "$xray/libXRay.a" "$bridge" "$out/BridgeProbe.swift" \
      "$out/Cost.swift" "$out/$binary" >> "$out/inputs.txt"
  }
  if [[ "$report" == udp_video && -n "${experiment:-}" ]]; then
    build_r2
    bash tool/apply_macos_hev_udp.sh "$out/base"
    cp "$out/base/udp-build-info.txt" "$out/udp-build-info.txt"
    if [[ "${FV_UDP_CHANNELS:-false}" == true ]]; then
      xray="$PWD/build/mac-channel-sdk"
      registry="$xray/routing/Core/proxy/socks/fixture_channels_darwin.c"
      python3 -B "$stages/prepare_channel_hev.py" "$src" "$registry"
      FV_HEV_CHANNELS=1 rebuild_hev
      shasum -a 256 "$registry" "$src/src/core/src/hev-socks5-udp.c" "$src/src/core/src/hev-socks5.h" \
        "$src/src/hev-socks5-session-udp.c" >> "$out/inputs.txt"
      compile_probe "$slice" channels "${flags[@]}"
      ln "$out/channels" "$out/control"
      python3 -B "$stages/test_udp_video.py"
      if [[ "${FV_QUEUE_RELIEF:-disabled}" == credit-abba-ipv4 ]]; then
        python3 -B "$stages/test_udp_abba.py"
        python3 -B "$stages/udp_abba.py" "$out" --run
        exit 0
      fi
      python3 -B "$stages/udp_spike.py" "$out" --run
      exit 0
    fi
    python3 "$stages/udp_drain_stats.py" "$src"
    arms=(plain drain)
    if [[ "${FV_UDP_NATIVE_WAIT:-false}" == true ]]; then
      arms=(drain wait)
    fi
    for arm in "${arms[@]}"; do
      if [[ "$arm" == drain ]]; then
        python3 "$stages/udp_drain.py" "$src"
        python3 "$stages/test_udp_drain.py" "$src"
        if [[ "${FV_UDP_NATIVE_WAIT:-false}" == true ]]; then
          python3 -B "$stages/udp_native_wait.py" "$src"
        fi
      fi
      # Clean the complete slice between arms, including the private SOCKS core.
      if [[ "$arm" == wait ]]; then
        FV_HEV_NATIVE_WAIT=1 rebuild_hev
      else
        FV_HEV_NATIVE_WAIT=0 rebuild_hev
      fi
      if [[ "${FV_UDP_NATIVE_WAIT:-false}" == true ]]; then
        shasum -a 256 "$src/src/core/src/hev-socks5-udp.c" "$src/src/core/src/hev-socks5.h" >> "$out/inputs.txt"
      fi
      shasum -a 256 "$src/src/hev-socks5-session-udp.c" >> "$out/inputs.txt"
      compile_probe "$slice" "$arm" "${flags[@]}"
    done
    if [[ "$SCOPE" == macos-udp-fanout-spike ]]; then
      python3 "$stages/udp_spike.py" "$out" --run
    else
      python3 "$stages/$report.py" "$out" --run "$experiment"
    fi
    exit 0
  fi
  compile_probe "$hev" cost
  if [[ "$SCOPE" == macos-udp-fanout-procs ]]; then
    python3 "$stages/$report.py" "$out" --run --procs
  elif [[ "$SCOPE" == macos-udp-fanout-buffer ]]; then
    python3 "$stages/$report.py" "$out" --run --buffers
  else
    python3 "$stages/$report.py" "$out" --run
  fi
  exit 0
fi
build_r2
bash tool/apply_macos_hev_udp.sh "$out/base"
cp "$out/base/udp-build-info.txt" "$out/udp-build-info.txt"
python3 "$stages/mtu_queue.py" "$src"
for mtu in 4000 8000; do
  batch=10
  if [[ "$mtu" == 8000 ]]; then
    batch=5
    python3 "$stages/mtu_hev.py" "$src"
  fi
  rebuild_hev
  python3 "$stages/test_mtu_queue.py" "$src"
  if [[ "$mtu" == 8000 ]]; then
    python3 "$stages/mtu_compact.py" "$src"
    rebuild_hev
    python3 "$stages/test_mtu_compact.py" "$src" --output "$out/queue-compact.json"
  fi
  udp="$out/UDP-$mtu.swift"
  python3 "$stages/mtu_fanout.py" tool/fixtures/macos_embedded_udp_probe.swift "$udp" "$batch"
  xcrun swiftc -O -parse-as-library \
    -I "$slice/Headers" -L "$slice" -lhev-socks5-tunnel \
    -D MACOS_HEV_XRAY -D MACOS_HEV_DESKTOP_MEMORY -D MACOS_HEV_EMBEDDED_UDP_PROBE \
    -I packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/CXRay/include \
    -lresolv "$xray/libXRay.a" "$bridge" tool/fixtures/macos_packet_bridge_probe.swift \
    "$udp" -o "$out/probe-$mtu"
  shasum -a 256 "$xray/libXRay.a" "$bridge" "$src/src/hev-main.c" "$src/src/hev-config-const.h" \
    "$src/src/hev-socks5-session-udp.c" "$udp" "$out/probe-$mtu" >> "$out/inputs.txt"
done
python3 "$stages/fanout_report.py" "$out" --run --seconds "$duration"
