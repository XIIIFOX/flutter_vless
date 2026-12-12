#!/usr/bin/env bash
# One datagram per fresh process. A later success never replaces a failed exchange.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "${GITHUB_JOB:-}" == macos-released-udp ]]
[[ "$(git -C build/consumer rev-parse HEAD)" == "$CONSUMER" ]]
out="$PWD/build/udp-replies"
source tool/fetch_macos_probe_r2.sh
bash tool/test_macos_packet_bridge.sh "$out/HevSocks5Tunnel.xcframework/macos-arm64_x86_64" \
  --compile-embedded-udp "$out/XRay.xcframework/macos-arm64_x86_64" "$out/udp" "$bridge"
if [[ "${UDP_CASE:-}" == macos-udp-allocator ]]; then
  exec python3 tool/fixtures/hev-udp/test_allocator.py "$out"
fi
if [[ "${UDP_CASE:-}" == macos-udp-interrupt ]]; then
  source tool/compare_macos_udp.sh
fi
if [[ "${UDP_CASE:-}" == macos-trace-udp ]]; then
  exec python3 tool/trace_macos_udp.py "$out"
fi
failed=0
for ((i=1; i<=80; i++)); do
  for policy in 0 1; do
    export FV_UDP_DESKTOP="$policy"
    expected="gogc=10 gomemlimit_bytes=31457280"
    if [[ "$policy" == 1 ]]; then expected="gogc=100 gomemlimit_bytes=201326592"; fi
    for mode in ipv4 ipv6 fakedns fakedns6; do
      size=3972
      if [[ "$mode" == ipv6 || "$mode" == fakedns6 ]]; then size=3952; fi
      request=$size
      if (( i % 4 == 0 )); then request=32; fi
      log="$out/$policy-$mode-$i.log"
      if python3 tool/run_apple_runtime_probe.py --timeout 30 -- "$out/udp/probe" "$mode" "$request" "$size" > "$log" 2>&1 &&
         grep -Fq "UDP_POLICY=$expected" "$log" &&
         grep -Fq "PASS embedded UDP mode=$mode exact request=$request exact reply=$size" "$log"; then
        result=PASS
      else
        result=FAIL
        failed=$((failed + 1))
        cat "$log"
      fi
      echo "$i $policy $mode $request $size $result" | tee -a "$out/exchanges.txt"
    done
  done
done
echo "$failed failures in 640 independent exchanges"
test "$failed" -eq 0
