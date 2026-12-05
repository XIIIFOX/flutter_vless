#!/usr/bin/env python3
"""Summarize numeric Packet Tunnel snapshots copied from an iPhone over USB."""

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median

FIELDS = (
    "uptime_ns", "pid", "cpu_us", "footprint_bytes", "generation", "ready", "hev_running",
    "up_packets", "up_bytes", "down_packets", "down_bytes",
)
STATE = ("pid", "generation", "ready", "hev_running")
COUNTERS = ("up_packets", "up_bytes", "down_packets", "down_bytes")
MAX_WINDOW_NS = 10_000_000_000


def load(paths):
    samples = {}
    for path in paths:
        contents = path.read_text(encoding="ascii")
        # A USB copy can catch the final append in flight.
        if not contents.endswith("\n"):
            contents = contents[:contents.rfind("\n") + 1]
        reader = csv.reader(contents.splitlines())
        if next(reader, None) != list(FIELDS):
            raise ValueError(f"{path}: unexpected provider sample header")
        for line, values in enumerate(reader, 2):
            try:
                if len(values) != len(FIELDS):
                    raise ValueError("unexpected column count")
                row = dict(zip(FIELDS, map(int, values)))
                if min(row.values()) < 0 or row["pid"] == 0:
                    raise ValueError("invalid numeric sample")
                if any(row[key] not in (0, 1) for key in ("ready", "hev_running")):
                    raise ValueError("invalid forwarding state")
                if samples.setdefault(row["uptime_ns"], row) != row:
                    raise ValueError("conflicting samples at the same uptime")
            except ValueError as error:
                raise ValueError(f"{path}:{line}: {error}") from error
    if len(samples) < 2:
        raise ValueError("at least two numeric provider samples are required")
    return [samples[key] for key in sorted(samples)]


def cpu_summary(windows):
    duration = sum(window["seconds"] for window in windows)
    if not duration:
        return {"windows": 0, "seconds": 0, "mean_pct_one_core": None, "peak_pct_one_core": None}
    return {
        "windows": len(windows),
        "seconds": duration,
        "mean_pct_one_core": sum(window["cpu_us"] for window in windows) / (duration * 10_000),
        "peak_pct_one_core": max(window["cpu_pct_one_core"] for window in windows),
    }


def summarize(samples, active_min_mbps):
    windows = []
    transitions = []
    inbound_zero_streak = 0
    longest_inbound_zero = 0
    first_uptime = samples[0]["uptime_ns"]
    for left, right in zip(samples, samples[1:]):
        elapsed = right["uptime_ns"] - first_uptime
        span = right["uptime_ns"] - left["uptime_ns"]
        seconds = span / 1e9
        changed = [key for key in STATE if left[key] != right[key]]
        if changed:
            transitions.append({"elapsed_seconds": elapsed / 1e9, **{key: right[key] for key in changed}})
        window = {"end_seconds": elapsed / 1e9, "seconds": seconds}
        windows.append(window)

        if left["pid"] == right["pid"]:
            cpu = right["cpu_us"] - left["cpu_us"]
            if cpu < 0:
                raise ValueError("process CPU counter decreased on the same PID")
            window.update(cpu_us=cpu, cpu_pct_one_core=cpu / (seconds * 10_000))

        counters = {key: right[key] - left[key] for key in COUNTERS}
        if span >= MAX_WINDOW_NS:
            window["status"] = "sample_gap"
        elif changed:
            window["status"] = "transition"
        elif not (right["ready"] and right["hev_running"]):
            window["status"] = "forwarding_not_ready"
        elif min(counters.values()) < 0:
            window["status"] = "counter_reset"
        else:
            mbps = counters["down_bytes"] * 8 / (seconds * 1e6)
            window.update(status="forwarding", down_mbps=mbps, **counters)

        if window["status"] == "forwarding" and not counters["down_bytes"] and counters["up_bytes"]:
            inbound_zero_streak += span
            longest_inbound_zero = max(longest_inbound_zero, inbound_zero_streak)
        else:
            inbound_zero_streak = 0

    forwarding = [window for window in windows if window["status"] == "forwarding"]
    footprint = [row["footprint_bytes"] / 2**20 for row in samples]
    return {
        "samples": len(samples),
        "observed_seconds": windows[-1]["end_seconds"],
        "phys_footprint_mib": {"start": footprint[0], "median": median(footprint), "peak": max(footprint), "end": footprint[-1]},
        "process_cpu": cpu_summary([window for window in windows if "cpu_us" in window]),
        "active_min_mbps": active_min_mbps,
        "active_cpu": cpu_summary([window for window in forwarding if window["down_mbps"] >= active_min_mbps]),
        "forwarding_windows": len(forwarding),
        "tunnel_forwarded_bytes": {
            key: sum(window[key] for window in forwarding) for key in ("up_bytes", "down_bytes")
        },
        "longest_zero_down_positive_up_seconds": longest_inbound_zero / 1e9,
        "idle_windows": sum(not (window["up_bytes"] or window["down_bytes"]) for window in forwarding),
        "unknown_progress_windows": len(windows) - len(forwarding),
        "transitions": transitions,
        "windows": windows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path, nargs="+", help="CSV snapshots from one device boot")
    parser.add_argument("--active-min-mbps", type=float, default=25.0)
    args = parser.parse_args()
    if args.active_min_mbps <= 0 or not math.isfinite(args.active_min_mbps):
        parser.error("--active-min-mbps must be finite and positive")
    try:
        report = summarize(load(args.snapshots), args.active_min_mbps)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
