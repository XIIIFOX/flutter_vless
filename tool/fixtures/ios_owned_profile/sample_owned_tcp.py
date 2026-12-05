#!/usr/bin/env python3
"""Sample the one established iPhone fixture connection without packet capture."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from ios_owned_traffic import private_json

COUNTERS = {"bytes_in": "bytes_in", "bytes_out": "bytes_out", "rx_dupe": "rx_dupe",
            "rx_ooo": "rx_ooo", "re-tx": "nettop_retx"}
OBSERVATIONS = {"rcvsize": "receive_size", "tx_win": "send_window"}


def still_owned(pid, configuration):
    result = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "uid=,command="],
                            capture_output=True, text=True, timeout=5)
    if result.returncode:
        return False
    fields = result.stdout.strip().split(None, 1)
    return (len(fields) == 2 and int(fields[0]) == os.getuid() and
            fields[1].endswith(f"xray run -config {configuration}"))


def relay_sample(pid, phone, client, previous):
    result = subprocess.run(["/usr/bin/nettop", "-n", "-x", "-m", "tcp", "-p", str(pid), "-L", "1"],
                            capture_output=True, text=True, timeout=8)
    stamp = {"wall_time_ms": time.time_ns() // 1_000_000, "nettop_status": result.returncode}
    rows = list(csv.reader(result.stdout.splitlines()))
    if not rows:
        return stamp
    header = rows[0]
    matches = [
        row for row in rows[1:] if len(row) >= len(header) - 1 and
        row[header.index("interface")] == "en0" and row[header.index("state")] == "Established" and
        f'{phone["host"]}:{phone["port"]}' in row[1] and f"{client}:" in row[1]
    ]
    stamp["exact_flow_matches"] = len(matches)
    if len(matches) != 1:
        return stamp
    flow = matches[0]
    digest = hashlib.blake2b(flow[1].encode(), key=bytes.fromhex(phone["bearer"]), digest_size=6).digest()
    stamp["flow_id"] = int.from_bytes(digest, "big")
    for raw, field in (COUNTERS | OBSERVATIONS).items():
        value = flow[header.index(raw)].strip()
        if value.isascii() and value.isdigit():
            stamp[field] = int(value)
    rtt = flow[header.index("rtt_avg")].strip()
    match = re.fullmatch(r"([0-9.]+)\s*(ns|us|µs|ms|s)", rtt)
    if match:
        scale = {"ns": 0.001, "us": 1, "µs": 1, "ms": 1000, "s": 1_000_000}
        stamp["rtt_avg_us"] = round(float(match[1]) * scale[match[2]], 2)
    if previous.get("flow_id") == stamp["flow_id"]:
        for name in COUNTERS.values():
            if name in previous and name in stamp and stamp[name] >= previous[name]:
                stamp[f"delta_{name}"] = stamp[name] - previous[name]
        stamp["sample_elapsed_ms"] = stamp["wall_time_ms"] - previous["wall_time_ms"]
    return stamp


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--interval", type=int, choices=(15, 30, 60), default=30)
    args = parser.parse_args()
    state = args.run_dir.parent
    phone = private_json(state / "phone-input.json")
    client = private_json(state / "underlay.json")["client"]
    pid = private_json(args.run_dir / "owned-pids.json")["peer_pid"]
    config = args.run_dir / "peer.json"
    previous = {}
    deadline = time.monotonic() + 3300
    with (args.run_dir / "peer-tcp-periodic.jsonl").open("x", buffering=1) as output:
        while time.monotonic() < deadline and still_owned(pid, config):
            try:
                sample = relay_sample(pid, phone, client, previous)
            except (subprocess.TimeoutExpired, ValueError):
                sample = {"wall_time_ms": time.time_ns() // 1_000_000, "sample_error": 1}
            output.write(json.dumps(sample, separators=(",", ":")) + "\n")
            if sample.get("flow_id") is not None:
                previous = sample
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
