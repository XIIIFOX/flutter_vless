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
# Build both red and green fault controls with the same one-shot wrapper.
cp "$src/src/hev-socks5-session-udp.c" "$out/session.c"
cp "$src/third-part/hev-task-system/src/lib/io/socket/hev-task-io-socket.c" "$out/socket.c"
python3 "$tests/test_interrupt.py" inject "$src"
rebuild_hev
bash tool/test_macos_packet_bridge.sh "$slice" --compile-embedded-udp "$xray" "$out/before" "$bridge"
git -C "$src" apply "$patches/hev-udp-interrupted.patch" "$patches/hev-udp-mapdns.patch"
rebuild_hev
bash tool/test_macos_packet_bridge.sh "$slice" --compile-embedded-udp "$xray" "$out/after" "$bridge"
python3 "$tests/test_interrupt.py" compare "$out/before/probe" "$out/after/probe" "$out" || status=1
# Restore the uninstrumented r2 inputs, apply the actual candidate, and verify its archive.
git -C "$src" apply --reverse "$patches/hev-udp-mapdns.patch" "$patches/hev-udp-interrupted.patch"
cp "$out/session.c" "$src/src/hev-socks5-session-udp.c"
cp "$out/socket.c" "$src/third-part/hev-task-system/src/lib/io/socket/hev-task-io-socket.c"
bash tool/apply_macos_hev_udp.sh "$out/base" | tee "$out/regressions.log"
cp "$out/base/udp-build-info.txt" "$out/udp-build-info.txt"
bash tool/test_macos_packet_bridge.sh "$slice" --compile-embedded-udp "$xray" "$out/candidate" "$bridge"
if strings "$slice/libhev-socks5-tunnel.a" | grep -F 'FV_UDP_EINTR' >/dev/null; then
  echo "Unexpected injection hook in uninstrumented candidate"
  exit 1
fi
if ((status != 0)); then echo 'See negative control and comparison logs'; fi
exit "$status"
