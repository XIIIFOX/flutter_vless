# Sourced by repeat_macos_udp.sh in the dedicated GitHub-hosted job.
tests=tool/fixtures/hev-udp
patches="$PWD/third_party/hev-macos-candidate"
status=0
# Use the published binaries for the port collision. No HEV hooks in this proof.
python3 "$tests/test_collision.py" "$out/udp/probe" "$out" || status=1
build_r2
if bash "$tests/run.sh" "$src" > "$out/negative-control.log"; then
  echo "r2 unexpectedly passed the fault tests"
  exit 1
fi
grep -Fq 'FAIL mode=recvmsg EINTR' "$out/negative-control.log"
python3 "$tests/test_interrupt.py" inject "$src"
rebuild_hev
bash tool/test_macos_packet_bridge.sh "$slice" --compile-embedded-udp "$xray" "$out/before" "$bridge"
git -C "$src" apply "$patches/hev-udp-interrupted.patch" "$patches/hev-udp-mapdns.patch"
bash "$tests/run.sh" "$src" | tee "$out/regressions.log"
rebuild_hev
bash tool/test_macos_packet_bridge.sh "$slice" --compile-embedded-udp "$xray" "$out/after" "$bridge"
python3 "$tests/test_interrupt.py" compare "$out/before/probe" "$out/after/probe" "$out" || status=1
# New processes use no injected failures. Check both families with and without DNS.
python3 tool/trace_macos_udp.py "$out" after || status=1
exit "$status"
