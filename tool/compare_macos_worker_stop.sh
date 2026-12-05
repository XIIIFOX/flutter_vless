#!/usr/bin/env bash
# Only for the disposable hosted Intel utun fixture.
set -euo pipefail
[[ "$GITHUB_JOB" == macos-released-default && "$RUNNER_ENVIRONMENT" == github-hosted && "$RUNNER_ARCH" == X64 ]]
dir="$PWD/build/default-runtime"
bridge="$PWD/build/consumer/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift"
bash tool/test_macos_probe_worker_stop.sh
FLUTTER_VLESS_HEV_JOIN_QUIT=1 bash tool/test_macos_packet_bridge.sh \
  "$dir/HevSocks5Tunnel.xcframework/macos-arm64_x86_64" --compile-native-tcp-utun \
  "$dir/XRay.xcframework/macos-arm64_x86_64" "$dir/tcp-joined" "$bridge"
python3 -u - "$dir" <<'PY'
import hashlib, json, subprocess, sys
from pathlib import Path

root=Path(sys.argv[1])
variants = {"original":root/"tcp/probe", "joined":root/"tcp-joined/probe"}
receipt = {"binaries":{v:hashlib.sha256(p.read_bytes()).hexdigest() for v,p in variants.items()}, "attempts":[]}
for i, variant in enumerate(("original","joined","joined","original")*3,1):
    dest=root/f"lifecycle-{i:02}-{variant}"
    cmd=[sys.executable,"tool/run_macos_native_vision.py","--core",str(root/"peer"),
         "--probe",str(variants[variant]),"--profile","normal","--endpoint","default","--output",str(dest)]
    result=subprocess.run(cmd)
    record={"trial":i,"variant":variant,"all_gates_pass":result.returncode==0}
    path=dest/"native-tcp-utun.json"
    if path.is_file():
        report=json.loads(path.read_text())
        record.update(probe_status=report.get("probe_status"),restored=report.get("exact_owned_host_route_restored"),
                      complete=report.get("exact_transfer_verified"),rates=[p["mbit_s"] for p in report["phases"]])
    else:
        record["incomplete_receipt"]=True
    log=dest/"native-tcp-utun.log"
    record["worker_stop"]=[json.loads(line.split("=",1)[1]) for line in log.read_text(errors="replace").splitlines()
                            if line.startswith("MACOS_NATIVE_TCP_JOIN_QUIT=")] if log.is_file() else []
    record["stopped_state"]=[json.loads(line.split("=",1)[1]) for line in log.read_text(errors="replace").splitlines()
                            if line.startswith("MACOS_HEV_STOPPED_STATE=")] if log.is_file() else []
    (dest/"worker-stop.json").write_text(json.dumps(record,indent=2)+"\n")
    receipt["attempts"].append(record)
    (root/"lifecycle.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(record,flush=True)
    # Each child checks that the original route is available before starting its own session.
    # Missing measurements are retained and can never turn the job green.
if not all(r["all_gates_pass"] and (r["variant"]=="original" or len(r["worker_stop"])==2 and
           all(s["worker_exited"] and s["quit_finished"] and s["all_lwip_lists_empty"] for s in r["worker_stop"])) for r in receipt["attempts"]):
    raise SystemExit("Some original rate, integrity, lifecycle or process gates failed; consult each receipt")
PY
