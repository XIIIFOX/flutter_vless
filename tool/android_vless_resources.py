#!/usr/bin/env python3
"""Read only resource counters of the dedicated Android VPN daemon and its children."""
import argparse
import json
import re
import signal
import statistics
import subprocess
import threading
import time
from pathlib import Path


PACKAGE = "com.github.tfox.flutter_vless.test"
DAEMON = PACKAGE + ":RunSoLibXrayDaemon"
WORKERS = (DAEMON, "libxray.so", "libtun2socks.so")
# Guest uptime shares the elapsedRealtime time base used by the device receipt.
# No cmdline/env or diagnostic contents are read.
SHELL = r'''
printf 'UPTIME:'
cat /proc/uptime
printf 'TICKS:'
getconf CLK_TCK 2>/dev/null || echo 100
for proc in com.github.tfox.flutter_vless.test:RunSoLibXrayDaemon libxray.so libtun2socks.so; do
    for pid in $(pidof "$proc"); do
        if [ -r /proc/$pid/stat ]; then
            echo PROCESS:$proc:$pid
            cat /proc/$pid/stat
            grep -E '^(Uid|VmRSS|VmHWM|RssAnon|RssFile|RssShmem|VmSwap|Threads):' /proc/$pid/status 2>/dev/null || true
        fi
    done
done
'''


def snapshot(text, expected_uid):
    uptime, ticks_per_second = re.search(r"^UPTIME:(\d+(?:\.\d+)?) .*\nTICKS:(\d+)$", text, re.M).groups()
    candidates = []
    for block in text.split("PROCESS:")[1:]:
        lines = block.splitlines()
        if len(lines) < 3 or ") " not in lines[1]:
            continue
        name, pid = lines[0].rsplit(":", 1)
        fields = lines[1].rsplit(") ", 1)[1].split()
        uid = [int(line.split()[1]) for line in lines[2:] if line.startswith("Uid:")]
        if name not in WORKERS or uid != [expected_uid] or len(fields) <= 19:
            continue
        memory = {line.split(":", 1)[0]: int(line.split()[1])
                  for line in lines[2:] if line.startswith(("VmRSS:", "VmHWM:", "RssAnon:", "RssFile:",
                                                          "RssShmem:", "VmSwap:", "Threads:"))}
        candidates.append((name, int(fields[1]), {
            "pid": int(pid), "start_ticks": int(fields[19]), "cpu_ticks": int(fields[11]) + int(fields[12]),
            "rss_kib": memory.get("VmRSS"), "rss_hwm_kib": memory.get("VmHWM"),
            "rss_anon_kib": memory.get("RssAnon"), "rss_file_kib": memory.get("RssFile"),
            "rss_shmem_kib": memory.get("RssShmem"), "swap_kib": memory.get("VmSwap"),
            "threads": memory.get("Threads"),
        }))
    daemons = [worker for name, _, worker in candidates if name == DAEMON]
    if len(daemons) != 1:
        return {"guest_uptime_ms": round(float(uptime) * 1000), "ticks_per_second": int(ticks_per_second),
                "workers": {}}
    workers = {DAEMON: daemons[0]}
    for name in WORKERS[1:]:
        same_parent = [worker for role, parent, worker in candidates if role == name and parent == daemons[0]["pid"]]
        if same_parent:
            # One-shot Xray stats children also exist. The owned runtime is
            # the oldest matching child of this generation.
            workers[name] = min(same_parent, key=lambda row: row["start_ticks"])
    return {"guest_uptime_ms": round(float(uptime) * 1000), "ticks_per_second": int(ticks_per_second),
            "workers": workers}


def load_metrics(samples, receipt):
    start = receipt.get("started_ms")
    duration = receipt.get("elapsed_ms")
    load = [row for row in samples if start is not None and duration is not None
            and start <= row["guest_uptime_ms"] <= start + duration]
    report = {}
    for name in WORKERS:
        cpu = [after["workers"][name]["cpu_one_vcpu_pct"]
               for before, after in zip(load, load[1:])
               if name in before["workers"] and name in after["workers"]
               and "cpu_one_vcpu_pct" in after["workers"][name]]
        rss = [row["workers"][name]["rss_kib"] for row in load if name in row["workers"]
               and row["workers"][name]["rss_kib"] is not None]
        report[name] = {"load_cpu_windows": len(cpu),
                        "load_cpu_mean_percent": statistics.mean(cpu) if cpu else None,
                        "load_cpu_peak_percent": max(cpu, default=None),
                        "load_rss_peak_kib": max(rss, default=None)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--serial", choices=("emulator-5554",), required=True)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--transport", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base = [args.adb, "-s", args.serial, "shell"]
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    samples = []
    failed = 0
    deadline = time.monotonic() + args.seconds
    with (args.out / "vless-resources.jsonl").open("x") as stream:
        try:
            packages = subprocess.check_output(base + ["pm", "list", "packages", "-U", PACKAGE],
                                               text=True, timeout=5)
            uid = int(re.search(rf"^package:{re.escape(PACKAGE)} uid:(\d+)$", packages, re.M).group(1))
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            failed += 1
            stopped.set()
        while not stopped.is_set() and time.monotonic() < deadline:
            try:
                raw = subprocess.check_output(base + [SHELL], text=True, timeout=4)
                row = snapshot(raw, uid)
                if samples:
                    before = samples[-1]
                    elapsed_ms = row["guest_uptime_ms"] - before["guest_uptime_ms"]
                    for name, worker in row["workers"].items():
                        old = before["workers"].get(name)
                        if (old and elapsed_ms > 0 and row["ticks_per_second"] > 0
                            and (worker["pid"], worker["start_ticks"]) == (old["pid"], old["start_ticks"])):
                            delta = worker["cpu_ticks"] - old["cpu_ticks"]
                            if delta >= 0:
                                worker["cpu_one_vcpu_pct"] = 100000 * delta / row["ticks_per_second"] / elapsed_ms
                stream.write(json.dumps(row) + "\n")
                stream.flush()
                samples.append(row)
            except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
                failed += 1
            stopped.wait(5)
    receipt_path = args.out / "vless-receipt.json"
    receipt = json.loads(receipt_path.read_text()) if receipt_path.is_file() else {}
    report = {"transport": args.transport, "samples": len(samples), "failed_samples": failed,
              "samples_with_owned_worker": sum(bool(row["workers"]) for row in samples),
              "load_workers": load_metrics(samples, receipt)}
    (args.out / "vless-resource-coverage.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
