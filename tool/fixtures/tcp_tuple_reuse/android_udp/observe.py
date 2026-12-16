"""Observe one preinstalled, isolated ranchu test. No install or VPN permission changes."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import zipfile

from build import NATIVE, QUEUE_HASH, CANDIDATE_HASH
from fin_probe import client as fin
from report import PRESSURE_MODES, annotate_drops, audit, check, diagnostic


PACKAGE = "test.vless.tuple"
SNMP = """awk '$1=="Udp:" && !seen++ {for (i=2;i<=NF;i++) if($i=="RcvbufErrors" || $i=="InErrors") a[i]=$i; next} $1=="Udp:" { for(i in a) print a[i],$i }' /proc/net/snmp"""
SOCKETS = r"""
app=test.vless.tuple
uid=$(run-as "$app" id -u) || exit 1
case "$uid" in ''|*[!0-9]*) exit 2;; esac
{
  for type in test.vless.tuple libstock.so libpatched.so libqueue.so libcandidate.so libxray.so libxrayfin.so; do
    for pid in $(pidof "$type"); do
      owner=$(run-as "$app" awk '/^Uid:/ {print $2}' /proc/$pid/status)
      [ "$owner" = "$uid" ] || exit 3
      role=tun
      if [ "$type" = libxray.so ] || [ "$type" = libxrayfin.so ]; then
        role=$(run-as "$app" cat /proc/$pid/cmdline | grep -aoE "(client|server)\.json" | cut -d. -f1)
      elif [ "$type" = test.vless.tuple ]; then
        role=app
      fi
      run-as "$app" ls -l /proc/$pid/fd | awk -v role="$role" '$NF ~ /^socket:\[[0-9]+\]$/ {print "owner", substr($NF,9,length($NF)-9),role}'
    done
  done
  awk -v uid="$uid" '$8==uid {print "table",$10, (substr($3,length($3)-3)=="46A3" ? "sink" : "origin"), $NF}' /proc/net/udp /proc/net/udp6
} | awk '$1=="owner" {r[$2]=$3} $1=="table" && $2 in r {role=r[$2]; if(role=="app")role=$3; print role,$4}'
"""

def observe_tcp(shell, path, digest):
    from report_tcp import analyze
    result = "files/candidate-ws.json"
    check(not shell("run-as", PACKAGE, "ls", result, required=False), "Fresh TCP install required")
    status = shell("am", "start", "-W", "-S", "-n", PACKAGE + "/.Launch",
                   "--es", "arm", "candidate", "--ez", "xray", "true", "--ez", "bulk", "false")
    check("Status: ok" in status, "TCP launch failed")
    start = time.monotonic()
    retired = None
    while time.monotonic() - start < 200:
        time.sleep(2 if time.monotonic() - start > 112 else 10)
        text = shell("run-as", PACKAGE, "cat", result, required=False)
        try:
            data = json.loads(text)
        except ValueError:
            # The stock TCP harness closes both workers before writing JSON.
            if not (shell("pidof", "libxray.so", required=False) and
                    shell("pidof", "libcandidate.so", required=False)):
                retired = retired or time.monotonic()
                check(time.monotonic() - retired < 8, "Missing completed TCP receipt")
            continue
        data.update(apk_sha256=digest, worker_sha256=CANDIDATE_HASH)
        path.write_text(json.dumps(data) + "\n", encoding="utf-8")
        trial, _, _ = analyze(data, 1)
        print(trial)
        return trial["passed"]
    raise TimeoutError("TCP receipt deadline")


def check_tcp_mode(dex, combined, half_close, client_uplink2=False, client_pool32=False):
    check(sum((half_close, client_uplink2, client_pool32)) <= int(combined), "Wrong TCP client controls")
    check((b"Ltest/vless/tuple/TcpWaves;" in dex) == combined, "Mixed test APK and --combined must match")
    check(all((marker in dex) == half_close for marker in (b"client_half_close", b"half_close_ns", b"eof_ns")),
          "TCP client shutdown APK and --half-close must match")
    check(all((marker in dex) == client_uplink2 for marker in
              (b"Ltest/vless/tuple/ClientUplink;", b"client_tcp_policy", b"fixture-tcp-uplink2", b"client-uplink2")),
          "VLESS client APK and --client-uplink2 must match")
    check((b"client-pool32" in dex) == client_pool32 and all(
        (marker in dex) == (client_uplink2 or client_pool32) for marker in (b"client_control", b"tcp_slots")),
        "Wrong paired TCP pool APK")


def run_trial(args):
    check(not args.fin_arm or args.client_pool32 or args.client_uplink2, "Unpaired FIN probe")
    check(re.fullmatch(r"emulator-[0-9]{4,5}", args.serial) and 1024 <= args.port <= 65535
          and args.port != 5037, "Use an isolated ADB server and explicit emulator serial")
    check(re.fullmatch(r"[a-z0-9-]+", args.label), "Invalid trial label")
    check(not (args.half_close or args.client_uplink2 or args.client_pool32) or args.combined,
          "TCP controls require --combined")
    if args.combined:
        check(args.seconds in (120, 3600) and not (args.pressure or args.tcp or args.pause_ms),
              "Use --combined with 120 or 3600 seconds and no other workload")
        args.pressure = "steady"
    check(not args.pressure or (args.arm == "candidate" and not args.tcp),
          "Pressure tests need the UDP candidate")
    check(not args.pause_ms or (args.pressure and args.pressure != "steady"), "Unexpected pause")
    if args.tcp:
        check(args.arm == "candidate" and args.seconds is None, "Use candidate and no seconds for TCP")
    else:
        check(args.seconds and 5 <= args.seconds <= 3600 and args.seconds % 5 == 0, "Invalid duration")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    label = args.label
    path = out / (label + ".json")
    checkpoints = out / (label + "-progress.jsonl")
    counters = out / (label + "-drops.jsonl")
    check(not any(p.exists() for p in (path, checkpoints, counters)), "Fresh outputs required")

    def adb(*cmd, required=True):
        result = subprocess.run(["adb", "-P", str(args.port), "-s", args.serial, *cmd],
                                text=True, capture_output=True, timeout=45)
        if result.returncode:
            if required:
                raise RuntimeError("ADB operation failed on the designated emulator")
            return ""
        return result.stdout.strip()

    def shell(*cmd, **kwargs):
        return adb("shell", *cmd, **kwargs)

    def verify():
        check(adb("emu", "avd", "name").splitlines()[0] == args.avd, "Wrong emulator")
        for key, value in (("ro.boot.qemu.avd_name", args.avd), ("ro.kernel.qemu", "1"),
                           ("ro.build.version.sdk", "35"), ("ro.product.cpu.abi", "arm64-v8a"),
                           ("sys.boot_completed", "1")):
            check(shell("getprop", key) == value, "Unexpected AVD identity or state")
        check(shell("getprop", "ro.hardware").startswith("ranchu"), "Not ranchu")
        apk = shell("pm", "path", PACKAGE)
        check(re.fullmatch(r"package:/data/app/[a-zA-Z0-9._=~+/-]+/base\.apk", apk), "Installed APK")
        expected = hashlib.sha256(args.apk.read_bytes()).hexdigest()
        check(shell("sha256sum", apk[8:]).split()[0] == expected, "APK mismatch")
        with zipfile.ZipFile(args.apk) as archive:
            check_tcp_mode(archive.read("classes.dex"), args.combined, args.half_close,
                           args.client_uplink2, args.client_pool32)
            native = dict(NATIVE)
            fin.verify_dex(archive.read("classes.dex"), args.fin_arm)
            check(("lib/arm64-v8a/"+fin.LIB in archive.namelist()) == bool(args.fin_arm), "FIN binary mismatch")
            if args.fin_arm:
                native[fin.LIB] = fin.SHA
            if args.arm == "candidate":
                native["libcandidate.so"] = CANDIDATE_HASH
            elif args.arm not in ("stock", "patched"):
                native["libqueue.so"] = QUEUE_HASH
            for name, digest in native.items():
                entry = "lib/arm64-v8a/" + name
                check(archive.namelist().count(entry) == 1 and
                      hashlib.sha256(archive.read(entry)).hexdigest() == digest, "Native worker mismatch")
        return expected

    def snapshot(stage, live=False):
        data = dict(stage=stage)
        values = {key: int(n) for key, n in (s.split() for s in shell(SNMP).splitlines())}
        check(set(values) == {"InErrors", "RcvbufErrors"}, "Missing kernel counters")
        data.update(values)
        if live:
            drops = {}
            for row in shell(SOCKETS).splitlines():
                role, value = row.split()
                check(role in ("server", "client", "tun", "sink", "origin") and
                      role not in drops and value.isdigit(), "Ambiguous UDP socket identity")
                drops[role] = int(value)
            data["drops"] = drops
        with counters.open("a", encoding="utf-8") as log:
            log.write(json.dumps(data) + "\n")

    seen = []

    def sync():
        text = shell("run-as", PACKAGE, "tail", "-n", "+" + str(len(seen)+1),
                     "app_tuple/progress.jsonl", required=False)
        with checkpoints.open("a", encoding="utf-8") as log:
            for line in text.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    break  # Concurrent append. Reread this row on the next poll.
                check(not seen or row["ns"] > seen[-1]["ns"], "Repeated checkpoint")
                seen.append(row)
                log.write(line + "\n")
        if seen:
            print(label, len(seen)-1, "verified bytes", seen[-1]["verified_bytes"], flush=True)

    digest = verify()
    for process in ("libxray.so", fin.LIB, "libqueue.so", "libcandidate.so", "libstock.so", "libpatched.so"):
        check(not shell("pidof", process, required=False), "A worker is already running")
    if args.tcp:
        try:
            return observe_tcp(shell, path, digest)
        finally:
            if verify() == digest:
                shell("am", "force-stop", PACKAGE)
    for old in ("files/udp.json", "app_tuple/progress.jsonl"):
        if shell("run-as", PACKAGE, "ls", old, required=False):
            archive = old + "." + label
            check(not shell("run-as", PACKAGE, "ls", archive, required=False), "Old result exists")
            shell("run-as", PACKAGE, "mv", old, archive)
    snapshot("before")
    delay_ms = args.pause_ms or (0 if args.pressure == "steady" else 45)
    extra = ["--es", "pressure", args.pressure, "--ei", "pause_ms", str(delay_ms)] if args.pressure else []
    status = shell("am", "start", "-W", "-S", "-n", PACKAGE + "/.Launch",
                   "--es", "arm", args.arm, "--ei", "seconds", str(args.seconds), *extra)
    check("Status: ok" in status, "Launch failed")
    start = time.monotonic()
    retired = None
    try:
        while time.monotonic() - start < args.seconds + 40:
            elapsed = time.monotonic() - start
            delay = 2 if args.seconds <= 30 or elapsed > args.seconds-4 else (
                6 if elapsed < 4 else min(60, args.seconds-elapsed-1))
            time.sleep(delay)
            elapsed = time.monotonic() - start
            active = bool(shell("pidof", "libxray.so", required=False))
            sync()
            if active and 4 < elapsed <= args.seconds + .5:
                snapshot(round(elapsed, 2), live=True)
            if active and elapsed < args.seconds - 1:
                continue
            text = shell("run-as", PACKAGE, "cat", "files/udp.json", required=False)
            if not text:
                if not active and elapsed > 5:
                    retired = retired or time.monotonic()
                    check(time.monotonic() - retired < 8, "Worker exited without a receipt")
                continue
            receipt = json.loads(text)
            receipt["apk_sha256"] = digest
            check(receipt.get("fin_mode") == ("fin-"+args.fin_arm if args.fin_arm else None), "FIN mode mismatch")
            if args.fin_arm:
                receipt["fin_client_sha256"] = fin.SHA
            if args.arm == "candidate":
                receipt["worker_sha256"] = CANDIDATE_HASH
            path.write_text(json.dumps(receipt) + "\n", encoding="utf-8")
            sync()
            snapshot("after")
            check(receipt["arm"] == args.arm and receipt["seconds"] == args.seconds and
                  receipt["samples"] == seen, "Wrong receipt or incomplete checkpoints")
            check(receipt.get("pressure", {}).get("mode") == args.pressure, "Wrong pressure mode")
            check(("tcp" in receipt) == args.combined, "Wrong TCP wave workload")
            check(receipt.get("tcp", {}).get("client_half_close", False) is args.half_close,
                  "Wrong TCP client shutdown mode")
            check(("client_tcp_policy" in receipt.get("tcp", {})) == args.client_uplink2,
                  "Wrong VLESS client timer mode")
            expected = "client-uplink2" if args.client_uplink2 else "client-pool32" if args.client_pool32 else None
            check(receipt.get("tcp", {}).get("client_control") == expected, "Wrong TCP client pool test")
            if args.pressure:
                check(receipt["pressure"]["planned_pause_ms"] == delay_ms, "Wrong pressure delay")
            row, _ = audit(label, receipt)
            annotate_drops(row, diagnostic(path, row))
            print(row)
            return row["passed"]
        raise TimeoutError("UDP receipt deadline")
    finally:
        if verify() == digest:
            shell("am", "force-stop", PACKAGE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--fin-arm", choices=fin.ARMS)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--avd", required=True)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--arm", choices=("stock", "patched", "candidate", "pause", "guard", "readback", "tuned"), required=True)
    parser.add_argument("--seconds", type=int, help="UDP only, a multiple of five seconds")
    parser.add_argument("--tcp", action="store_true", help="Repeat the original TCP six-wave workload")
    parser.add_argument("--combined", action="store_true", help="Run steady UDP and three TCP reuse waves")
    control = parser.add_mutually_exclusive_group()
    control.add_argument("--half-close", action="store_true", help="Require client half-close after each TCP send")
    control.add_argument("--client-uplink2", action="store_true", help="Require VLESS TCP client uplinkOnly=2")
    control.add_argument("--client-pool32", action="store_true", help="Require default 32-slot TCP timer control")
    parser.add_argument("--pressure", choices=PRESSURE_MODES, help="Separate sender/server experiment")
    parser.add_argument("--pause-ms", choices=(45, 136), type=int,
                        help="Sender delay before packet 8,192 (default 45 ms in pressure trials)")
    if not run_trial(parser.parse_args()):
        raise SystemExit("Gate failed, receipt retained")
