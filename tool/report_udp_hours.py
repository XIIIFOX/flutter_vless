#!/usr/bin/env python3
"""Minute-level context for sustained UDP trials, including failed hours.

Run after report_udp_trials.py. Keep raw peaks and all TCP intervals in
the reports. Quiet comparisons use only windows outside the TCP waves.
"""
import argparse
from collections import defaultdict
from pathlib import Path
from statistics import median

from report_udp_trials import collect, read, render, require


def average(values, durations):
    return sum(a * b for a, b in zip(values, durations)) / sum(durations)


def summarize(trial, samples, first, *, ticks=(), counters=None):
    """Twelve original five-second samples, timed with their own clocks."""
    windows = samples[first:first+12]
    require(len(windows) == 12, "incomplete minute")
    android = trial["platform"] == "Android emulator"
    start = first * 5
    verified = [int(w["verified"]) for w in windows]
    rss = [float(w["rss_mib"]) for w in windows]
    wave = [int(w.get("wave", 0)) for w in windows]
    cpu = [float(w["cpu_pct" if android else "process_cpu_pct"]) for w in windows]
    seconds = [int(w["elapsed_ns"]) / 1e9 if android else float(w["seconds"]) for w in windows]
    scheduled = not android and trial["etw_peak_pct"] is not None
    if scheduled:
        etw = [float(w["schedule_cpu_pct"]) for w in windows]
        clocks = [float(w["schedule_ms"])/1000 for w in windows]
    else:
        etw, clocks = [], []
    source = "process" if android else ("ETW" if scheduled else "")
    # Use ETW for Windows unit cost. Preserve even zero-tick process samples.
    units = []
    if source:
        for i, count in enumerate(verified):
            if count and not wave[i]:
                t = clocks[i] * etw[i] if scheduled else seconds[i] * cpu[i]
                units.append(10000 * t / count)
    second_peak = None
    if android:
        block = ticks[start:start+60]
        require(len(block) == 60, "missing Android seconds")
        second_peak = max(float(w["cpu_pct"]) for w in block)
    worker_gaps = None if android else sum(
        w["xray_zero_ticks"] == "True" or w["tun2socks_zero_ticks"] == "True" for w in windows)
    gc = counters or {}
    return dict(platform=trial["platform"], trial=trial["trial"], mode=trial["mode"],
                flags=trial["flags"], start_s=start, end_s=start+60, sampled_s=sum(seconds),
                verified=sum(verified), mbit_s=sum(verified)*1280*8/1e6/sum(seconds),
                zero_payload_windows=verified.count(0), tcp_windows=sum(bool(v) for v in wave),
                cpu_pct=average(cpu, seconds), cpu_peak_pct=max(cpu), cpu_1s_peak_pct=second_peak,
                worker_gap_windows=worker_gaps,
                etw_pct=average(etw, clocks) if scheduled else None,
                etw_peak_pct=max(etw) if scheduled else None, cost_clock=source,
                quiet_windows=len(units), quiet_us_per_packet=median(units) if units else None,
                rss_mib=median(rss), peak_rss_mib=max(rss),
                private_mib=None if android else median(float(w["private_mib"]) for w in windows),
                go_sample_s=gc.get("seconds"), go_alloc_bytes=gc.get("alloc"), go_sys_bytes=gc.get("sys"),
                go_gc_count=gc.get("numgc"), go_pause_ns=gc.get("pausetotalns"))


def minutes(folder, phone):
    trials = list(collect(folder, phone))
    require((folder/"udp-trials.csv").read_bytes() == render(trials).encode(), "stale trial index")
    full, ticks, counters = defaultdict(list), defaultdict(list), {}
    for kind in ("android-udp", "android-udp-pressure"):
        for w in read(folder, kind+"-windows"):
            key = ("Android emulator", w["trial"])
            (full if w["step_s"] == "5" else ticks)[key].append(w)
    for w in read(folder, "windows-intervals"):
        full[w["runner"], w["run"]].append(w)
    for w in read(folder, "windows-go"):
        if w["stage"] != "load" or int(w["duration_s"]) != 3600:
            continue
        offset = int(w["offset"])
        if offset % 60 == 13:
            key = (w["runner"], w["run"], offset)
            require(key not in counters, "duplicate Go snapshot")
            counters[key] = w
    for t in trials:
        if t["target_s"] != 3600:
            continue
        key = (t["platform"], t["trial"])
        windows = full.pop(key, [])
        require(len(windows) == 720, f"missing hourly windows {key}")
        for first in range(0, 720, 12):
            snapshot = None
            if key[0].startswith("windows-"):
                ck = (*key, first * 5 + 13)
                require(ck in counters, f"missing Go snapshot {ck}")
                snapshot = counters.pop(ck)
            yield summarize(t, windows, first, ticks=ticks.get(key, ()), counters=snapshot)
    require(not counters, "unmatched Go snapshots")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("phone", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = list(minutes(args.folder, args.phone))
    dest = args.folder / "udp-minutes.csv"
    data = render(rows).encode()
    if args.check:
        require(dest.read_bytes() == data, "stale minute table")
    else:
        dest.write_bytes(data)
    print(len(rows), "minute rows")


if __name__ == "__main__":
    main()
