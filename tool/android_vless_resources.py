#!/usr/bin/env python3
"""Read only resource counters of the dedicated Android VPN daemon and its children."""
import argparse
from collections import Counter
import json
import re
import shlex
import signal
import statistics
import subprocess
import threading
import time
from pathlib import Path


PACKAGE = "com.github.tfox.flutter_vless.test"
DAEMON = PACKAGE + ":RunSoLibXrayDaemon"
WORKERS = (DAEMON, "libxray.so", "libtun2socks.so")
TUN_FIELDS = ("bytes", "packets", "errors", "dropped")
TUN_SAMPLE_MAX_OFFSET_MS = 500
# Exit status is the only failure detail retained from the remote shell.
TUN_READ_EXIT_STATES = {40: "owner_unavailable", 41: "identity_mismatch",
                        42: "interface_unavailable", 43: "counters_unavailable"}
TUN_SMAPS_GROWTH_KIB = 8 * 1024
TUN_SMAPS_CHECKPOINT_MS = 60_000
TUN_SMAPS_FIELDS = {"Rss": "rss_kib", "Pss": "pss_kib", "Anonymous": "anonymous_kib",
                   "Private_Dirty": "private_dirty_kib", "Pss_Anon": "pss_anon_kib"}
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

# A TUN descriptor's kernel fdinfo supplies the interface name. The debug test
# UID can use run-as where the adb shell cannot inspect the worker's fdinfo.
# Check the process birth tick and network namespace on both sides of the
# counter read. Only the exact interface is queried, and no packets are read.
TUN_OWNER_SHELL = r'''
pid=$1
stat=$(cat "/proc/$pid/stat") || exit 1
set -- ${stat##*) }
namespace=$(readlink "/proc/$pid/ns/net") || exit 1
interface=$(awk '$1 == "iff:" && NF == 2 {
    if (name != "" && name != $2) exit 1
    name = $2
} END { if (name == "") exit 1; print name }' /proc/"$pid"/fdinfo/* 2>/dev/null) || exit 1
printf '%s %s %s\n' "${20}" "$namespace" "$interface"
'''

TUN_COUNTER_SHELL = r'''
set -f
pid=$1
package=$2
lookup=$3
expected_start=$4
namespace=$(readlink /proc/self/ns/net) || exit 40
owner() {
    sh -c "$lookup" sh "$pid" 2>/dev/null ||
        run-as "$package" sh -c "$lookup" sh "$pid" 2>/dev/null
}
index() {
    # IPv4-only interfaces can lack an if_inet6 row. The sysfs device and
    # inode are still mandatory and independently rechecked in that case.
    entries=$(cat /proc/net/if_inet6 2>/dev/null) || return 0
    printf '%s\n' "$entries" | awk -v expected="$interface" '$NF == expected && NF == 6 {
        if (found != "" && found != $2) exit 1
        found = $2
    } END { print found }'
}
before=$(owner) || exit 40
set -- $before
[ "$#" -eq 3 ] || exit 40
[ "$1" = "$expected_start" ] && [ "$2" = "$namespace" ] || exit 41
interface=$3
case "$interface" in
    tun[0-9]*) ;;
    *) exit 40 ;;
esac
case "$interface" in
    *[!a-z0-9]*) exit 40 ;;
esac
link="/sys/class/net/$interface"
inode_before=$(stat -L -c '%d:%i' "$link" 2>/dev/null) || exit 42
index_before=$(index) || exit 42
read -r uptime _ < /proc/uptime || exit 43
stats=$(awk -F: -v expected="$interface" '{
    name = $1
    sub(/^[[:space:]]+/, "", name)
    if (name == expected) print
}' /proc/net/dev 2>/dev/null) || exit 43
[ -n "$stats" ] || exit 43
inode_after=$(stat -L -c '%d:%i' "$link" 2>/dev/null) || exit 42
index_after=$(index) || exit 42
after=$(owner) || exit 40
[ "$after" = "$before" ] && [ "$inode_after" = "$inode_before" ] && [ "$index_after" = "$index_before" ] || exit 41
printf '%s\n%s\n%s\n%s\n%s\n' "$uptime" "$interface" "$inode_before" "$index_before" "$stats"
'''

# Runs only as the test app UID. Output contains five aggregate counters and
# the process identity check on each side of the read. No mapping is emitted.
TUN_SMAPS_SHELL = r'''
set -f
pid=$1
uid=$2
parent=$3
start=$4
identity() {
    local proc_status proc_stat exe
    proc_status=$(awk '$1 == "Uid:" {print $2, $3, $4, $5}' "/proc/$pid/status") || return 1
    [ "$proc_status" = "$uid $uid $uid $uid" ] || return 1
    proc_stat=$(cat "/proc/$pid/stat") || return 1
    set -- ${proc_stat##*) }
    [ "$2" = "$parent" ] && [ "${20}" = "$start" ] || return 1
    exe=$(readlink "/proc/$pid/exe") || return 1
    case "$exe" in */libtun2socks.so) ;; *) return 1 ;; esac
    printf '%s %s %s %s' "$uid" "$pid" "$parent" "$start"
}
if [ "$(id -u)" != "$uid" ]; then printf 'identity_unavailable\n'; exit 0; fi
before=$(identity 2>/dev/null) || { printf 'identity_unavailable\n'; exit 0; }
if ! counters=$(awk '$1 ~ /^(Rss|Pss|Anonymous|Private_Dirty|Pss_Anon):$/ &&
                     $2 ~ /^[0-9]+$/ && $3 == "kB" { print $1, $2 }' "/proc/$pid/smaps_rollup" 2>&1); then
    case "$counters" in
        *'Permission denied'*|*'Operation not permitted'*) printf 'denied\n' ;;
        *) printf 'unavailable\n' ;;
    esac
    exit 0
fi
after=$(identity 2>/dev/null) || { printf 'identity_unavailable\n'; exit 0; }
printf '%s\n%s\n%s\n' "$before" "$counters" "$after"
'''


def parse_tun_smaps(text, identity):
    reply = text.strip().splitlines()
    if len(reply) == 1 and reply[0] in ('denied', 'unavailable', 'identity_unavailable'):
        return {"state": reply[0]}
    expected = " ".join(map(str, identity))
    if len(reply) < 2 or reply[0] != expected or reply[-1] != expected:
        return {"state": "identity_unavailable"}
    counters = {}
    for line in reply[1:-1]:
        match = re.fullmatch(r"([A-Za-z_]+): ([0-9]+)", line)
        if not match or match[1] not in TUN_SMAPS_FIELDS or match[1] in counters:
            return {"state": "incomplete"}
        counters[match[1]] = int(match[2])
    if counters.keys() != TUN_SMAPS_FIELDS.keys():
        return {"state": "incomplete"}
    return {"state": "ok", **{field: counters[key] for key, field in TUN_SMAPS_FIELDS.items()}}


def read_tun_smaps(base, identity):
    uid, pid, parent, start = identity
    command = shlex.join(("run-as", PACKAGE, "sh", "-c", TUN_SMAPS_SHELL, "sh",
                          str(pid), str(uid), str(parent), str(start)))
    try:
        raw = subprocess.check_output(base + [command], text=True, timeout=1.5, stderr=subprocess.DEVNULL)
        return parse_tun_smaps(raw, identity)
    except subprocess.TimeoutExpired:
        return {"state": "timeout"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"state": "run_as_unavailable"}


class TunSmapsSampler:
    def __init__(self):
        self.identity = None
        self.last_good_rss = None
        self.last_attempt = None
        self.last_failed = False

    def sample(self, base, row, uid):
        worker = row["workers"].get("libtun2socks.so")
        daemon = row["workers"].get(DAEMON)
        if worker is None or daemon is None:
            return None
        identity = (uid, worker["pid"], daemon["pid"], worker["start_ticks"])
        if identity != self.identity:
            self.identity, self.last_good_rss, self.last_attempt, self.last_failed = identity, None, None, False
        now = row["guest_uptime_ms"]
        rss = worker["rss_kib"]
        age = now - self.last_attempt if self.last_attempt is not None else TUN_SMAPS_CHECKPOINT_MS
        if self.last_attempt is None:
            trigger = "start"
        elif age >= TUN_SMAPS_CHECKPOINT_MS:
            trigger = "checkpoint"
        elif not self.last_failed and rss is not None and self.last_good_rss is not None and (
                abs(rss - self.last_good_rss) >= TUN_SMAPS_GROWTH_KIB):
            trigger = "rss_change"
        else:
            return None
        self.last_attempt = now
        sample = read_tun_smaps(base, identity)
        self.last_failed = sample["state"] != "ok"
        if not self.last_failed:
            self.last_good_rss = rss
        return {"trigger": trigger, "worker_pid": worker["pid"], "worker_start_ticks": worker["start_ticks"],
                "status_rss_kib": rss, **sample}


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


def parse_tun_snapshot(text, worker):
    uptime, interface, sysfs_identity, index_hex, stats = text.splitlines()
    if (not re.fullmatch(r"tun[0-9]+", interface) or not re.fullmatch(r"[0-9]+:[1-9][0-9]*", sysfs_identity)
            or not re.fullmatch(r"[0-9a-fA-F]*", index_hex)):
        return None
    index = int(index_hex, 16) if index_hex else None
    name, fields = stats.split(":", 1)
    counters = fields.split()
    if index == 0 or name.strip() != interface or len(counters) != 16:
        return None
    if any(not re.fullmatch(r"[0-9]+", value) for value in counters):
        return None
    # /proc/net/dev has eight Receive columns and eight Transmit columns.
    values = {direction: {field: int(counters[offset + column]) for column, field in enumerate(TUN_FIELDS)}
              for direction, offset in (("rx", 0), ("tx", 8))}
    return {"ifname": interface, "ifindex": index, "sysfs_identity": sysfs_identity,
            "guest_uptime_ms": round(float(uptime) * 1000),
            "worker_pid": worker["pid"], "worker_start_ticks": worker["start_ticks"], **values}


def read_owned_tun(base, row):
    started = time.monotonic_ns()
    read = {"state": "worker_unavailable", "host_start_monotonic_ms": started // 1_000_000}
    row["tun_read"] = read
    worker = row["workers"].get("libtun2socks.so")
    if not worker:
        read["host_elapsed_ms"] = 0
        return None
    command = shlex.join(("sh", "-c", TUN_COUNTER_SHELL, "sh", str(worker["pid"]), PACKAGE,
                          TUN_OWNER_SHELL, str(worker["start_ticks"])))
    try:
        raw = subprocess.check_output(base + [command], text=True, timeout=1.5, stderr=subprocess.DEVNULL)
        tun = parse_tun_snapshot(raw, worker)
        if tun is None:
            read["state"] = "invalid_counters"
        else:
            read.update(state="ok", guest_offset_from_cpu_ms=tun["guest_uptime_ms"] - row["guest_uptime_ms"])
        return tun
    except subprocess.TimeoutExpired:
        read["state"] = "timeout"
    except subprocess.CalledProcessError as error:
        read["state"] = TUN_READ_EXIT_STATES.get(error.returncode, "command_failed")
    except (OSError, subprocess.SubprocessError):
        read["state"] = "command_failed"
    except (ValueError, OverflowError):
        read["state"] = "invalid_counters"
    finally:
        read["host_elapsed_ms"] = round((time.monotonic_ns() - started) / 1_000_000)
    return None


def tun_interval(before, after):
    if "tun" not in before or "tun" not in after:
        return "missing_endpoint"
    old, new = before["tun"], after["tun"]
    identity_fields = ("ifname", "ifindex", "sysfs_identity", "worker_pid", "worker_start_ticks")
    if any(old[key] != new[key] for key in identity_fields):
        return "identity_changed"
    interval_ms = new["guest_uptime_ms"] - old["guest_uptime_ms"]
    if interval_ms <= 0:
        return "nonincreasing_time"
    delta = {direction: {field: new[direction][field] - old[direction][field] for field in TUN_FIELDS}
             for direction in ("rx", "tx")}
    if any(value < 0 for direction in delta.values() for value in direction.values()):
        return "counter_reset"
    new["interval"] = {"elapsed_ms": interval_ms, **delta}
    packet_count = delta["rx"]["packets"] + delta["tx"]["packets"]
    offsets = [row["tun"]["guest_uptime_ms"] - row["guest_uptime_ms"] for row in (before, after)]
    if packet_count == 0 or any(not 0 <= offset <= TUN_SAMPLE_MAX_OFFSET_MS for offset in offsets):
        return "observed"
    hz = after["ticks_per_second"]
    if hz <= 0 or hz != before["ticks_per_second"]:
        return "observed"
    # The existing CPU sampler only publishes a percentage when the process
    # birth tick matches the previous row and the tick counter is monotonic.
    cpu_ticks = {role: worker["cpu_ticks"] - before["workers"][role]["cpu_ticks"]
                 for role, worker in after["workers"].items() if "cpu_one_vcpu_pct" in worker}
    if len(cpu_ticks) == len(WORKERS):
        cpu_ticks["combined"] = sum(cpu_ticks.values())
    if cpu_ticks:
        new["interval"]["cpu_ns_per_packet"] = {role: ticks * 1_000_000_000 / hz / packet_count
                                                 for role, ticks in cpu_ticks.items()}
    return "observed"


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


def load_tun_metrics(samples, receipt):
    start = receipt.get("started_ms")
    duration = receipt.get("elapsed_ms")
    load = [row for row in samples if start is not None and duration is not None
            and start <= row["guest_uptime_ms"] <= start + duration]
    intervals = []
    missed = Counter()
    for before, after in zip(load, load[1:]):
        old, new = before.get("tun"), after.get("tun")
        if old is None or new is None:
            missed["missing_endpoint"] += 1
        elif "interval" not in new:
            missed[after.get("tun_interval_state", "unavailable")] += 1
        elif not start <= old["guest_uptime_ms"] <= new["guest_uptime_ms"] <= start + duration:
            missed["outside_load"] += 1
        else:
            intervals.append(new["interval"])
    read_states = Counter(row.get("tun_read", {}).get("state", "ok" if "tun" in row else "unrecorded")
                          for row in load)
    # Summing an empty set would report zero drops even when nothing was read.
    counters = {direction: {field: sum(i[direction][field] for i in intervals) for field in TUN_FIELDS}
                for direction in ("rx", "tx")} if intervals else None
    return {"samples_with_owned_tun": sum("tun" in row for row in samples),
            "load_read_states": dict(read_states),
            "load_candidate_pairs": max(0, len(load) - 1),
            "load_excluded_pairs_by_reason": dict(missed),
            "load_intervals": len(intervals),
            "load_normalized_cpu_intervals": sum("combined" in i.get("cpu_ns_per_packet", {}) for i in intervals),
            "load_interval_ms": sum(i["elapsed_ms"] for i in intervals),
            "load_sampled_counters": counters}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--serial", choices=("emulator-5554",), required=True)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--transport", required=True)
    parser.add_argument("--tun-smaps", action="store_true", help="Sample owned tun2socks memory in the debug diagnostic fixture")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    base = [args.adb, "-s", args.serial, "shell"]
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    samples = []
    smaps = TunSmapsSampler() if args.tun_smaps else None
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
                cpu_poll_started_ms = time.monotonic_ns() // 1_000_000
                raw = subprocess.check_output(base + [SHELL], text=True, timeout=4)
                row = snapshot(raw, uid)
                row["host_cpu_poll_start_monotonic_ms"] = cpu_poll_started_ms
                tun = read_owned_tun(base, row)
                if tun is not None:
                    row["tun"] = tun
                if smaps is not None and (sample := smaps.sample(base, row, uid)) is not None:
                    row["tun_smaps"] = sample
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
                    row["tun_interval_state"] = tun_interval(before, row)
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
              "load_workers": load_metrics(samples, receipt),
              "tun": load_tun_metrics(samples, receipt)}
    if smaps is not None:
        report["tun_smaps_attempts_by_state"] = dict(Counter(row["tun_smaps"]["state"]
                                                            for row in samples if "tun_smaps" in row))
    (args.out / "vless-resource-coverage.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
