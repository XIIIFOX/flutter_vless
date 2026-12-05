#!/usr/bin/env python3
"""Compare applied retained objects with macOS process, traffic and Go samples."""
import argparse
import json
from pathlib import Path
from statistics import median

MIB = 2**20
COUNTERS = [
    "gc_cycles", "gc_cpu_seconds", "gc_mark_assist_cpu_seconds",
    "gc_mark_dedicated_cpu_seconds", "gc_mark_idle_cpu_seconds",
]


def sample_lines(path, load_wall_ms):
    rows = []
    with path.open() as file:
        for line in file:
            if not line.startswith("SDK_METRICS=") or not line.endswith("\n"):
                continue
            row = json.loads(line.split("=", 1)[1])
            runtime = row["runtime"]
            rows.append({
                "load_elapsed_s": (row["wall_ms"] - load_wall_ms) / 1000,
                "client_elapsed_s": row["elapsed_s"],
                "injected_retained_mib": row["fixture_retained_bytes"] / MIB,
                "charged_footprint_mib": (row["phys_footprint_bytes"] / MIB
                                          if row["phys_footprint_bytes"] is not None else None),
                "go_live_mib": runtime["heap_live_bytes"] / MIB,
                "go_heap_goal_mib": runtime["heap_goal_bytes"] / MIB,
                "go_runtime_memory_mib": runtime["runtime_memory_bytes"] / MIB,
                "go_soft_limit_mib": runtime["memory_limit_bytes"] / MIB,
                "go_workers": runtime["gomaxprocs"],
                "go_goroutines": runtime["goroutines"],
                **{name: runtime[name] for name in COUNTERS},
            })
    return rows


def segment(rows, windows, lower, upper):
    selected = [row for row in rows if lower <= row["load_elapsed_s"] <= upper]
    traffic = [window for window in windows
               if lower <= window["elapsed_s"] - window["window_s"] and window["elapsed_s"] <= upper]
    if len(selected) < 2:
        return None
    first, last = selected[0], selected[-1]
    gc_time_base = last["load_elapsed_s"] - first["load_elapsed_s"]
    memory = [row["charged_footprint_mib"] for row in selected if row["charged_footprint_mib"] is not None]
    duration = sum(window["window_s"] for window in traffic)
    byte_total = sum(window["verified_bytes"] for window in traffic)
    return {
        "native_metric_samples": len(selected),
        "native_metric_duration_s": gc_time_base,
        "seconds_with_complete_resource_windows": duration,
        "verified_bytes_in_complete_windows": byte_total,
        "traffic_mbit_s": byte_total * 8 / duration / 1e6 if duration else None,
        "cpu_mean_percent_one_core": (sum(window["cpu_percent_one_core"] * window["window_s"] for window in traffic) /
                                     duration if duration else None),
        "cpu_peak_percent_one_core": max((window["cpu_percent_one_core"] for window in traffic), default=None),
        "cpu_windows_ge_50_percent": sum(window["cpu_percent_one_core"] >= 50 for window in traffic),
        "rss_peak_mib": max((window["rss_mib"] for window in traffic), default=None),
        "rss_end_mib": traffic[-1]["rss_mib"] if traffic else None,
        "charged_footprint_mib": {"median": median(memory), "peak": max(memory), "last": memory[-1]} if memory else None,
        "go_marked_live_mib": {"median": median(row["go_live_mib"] for row in selected), "last": last["go_live_mib"]},
        "go_runtime_memory_last_mib": last["go_runtime_memory_mib"],
        "go_gc_cycles": last["gc_cycles"] - first["gc_cycles"],
        "go_gc_runtime_class_cpu_seconds": {name: last[name] - first[name] for name in COUNTERS if name != "gc_cycles"},
        "go_soft_limits_mib": sorted({row["go_soft_limit_mib"] for row in selected}),
    }


def summarize(trial, trace_file):
    load_start = trial["pressure_fixture"]["load_wall_start_ms"]
    rows = sample_lines(trace_file, load_start)
    runtime = trial["pressure_fixture"]
    transitions = []
    prior = None
    for row in rows:
        key = (row["injected_retained_mib"], row["go_soft_limit_mib"])
        if key != prior:
            transitions.append(row)
            prior = key
    first_growth = next((i for i, row in enumerate(rows) if row["injected_retained_mib"] > 0), None)
    full_pressure = next((i for i, row in enumerate(rows) if row["injected_retained_mib"] == 96), None)
    release = (next((i for i in range(full_pressure + 1, len(rows)) if rows[i]["injected_retained_mib"] == 0), None)
               if full_pressure is not None else None)
    growth_at = rows[first_growth]["load_elapsed_s"] if first_growth is not None else None
    high_at = rows[full_pressure]["load_elapsed_s"] if full_pressure is not None else None
    release_at = rows[release]["load_elapsed_s"] if release is not None else None
    before = rows[first_growth - 1] if first_growth is not None and first_growth > 0 else None
    after = rows[-1] if rows else None
    first_increase = next((r["load_elapsed_s"] - growth_at for r in rows
                           if growth_at is not None and r["load_elapsed_s"] >= growth_at and
                           r["injected_retained_mib"] > 0 and r["go_soft_limit_mib"] > 192), None)
    fixed_burst = None
    consecutive = 0
    burst_beginning = None
    for earlier, later in zip(rows, rows[1:]):
        if growth_at is None or earlier["load_elapsed_s"] < growth_at:
            continue
        elapsed = later["load_elapsed_s"] - earlier["load_elapsed_s"]
        if elapsed > 0 and (later["gc_cycles"] - earlier["gc_cycles"]) / elapsed >= 5:
            if consecutive == 0:
                burst_beginning = earlier["load_elapsed_s"] - growth_at
            consecutive += 1
            if consecutive == 3:
                fixed_burst = burst_beginning
                break
        else:
            consecutive = 0
    windows = trial["windows"]
    during_load = [window for window in windows if window["verified_bytes"] > 0]

    def phase(start, end):
        return segment(rows, windows, start, end)

    return {
        "policy": trial["policy"],
        "rooted_slab_mib": 16,
        "routing_domains": trial["synthetic_heap_domains"],
        "fixture_schedule": {"ramp_s": runtime["ramp_after_start_s"], "drop_s": runtime["drop_after_start_s"]},
        "elapsed_seconds": trial["seconds"],
        "verified_bytes": trial["verified_bytes"],
        "verified_window_bytes": sum(window["verified_bytes"] for window in windows),
        "verified_connections": trial["new_connections"],
        "goodput_mbit_s": trial["mbit_s"],
        "traffic_windows": len(windows),
        "zero_payload_windows": len(windows) - len(during_load),
        "cpu_mean_percent_one_core": trial["client_cpu_percent_one_core"],
        "process_cpu_seconds_during_load": trial["client_cpu_percent_one_core"] * trial["seconds"] / 100,
        "cpu_peak_percent_one_core": max(window["cpu_percent_one_core"] for window in windows),
        "rss_peak_mib": trial["client_rss_peak_mib"],
        "rss_last_mib": windows[-1]["rss_mib"],
        "before_ramp": before,
        "final_native_sample": after,
        "first_cap_increase_after_injection_s": first_increase,
        "first_sustained_gc_burst_after_injection_s": fixed_burst,
        "native_runtime_state_transitions": transitions,
        "segments": {
            "baseline_before_injection": phase(max(10, growth_at - 60), growth_at - 2) if growth_at is not None else None,
            "ramp": phase(growth_at, high_at) if growth_at is not None and high_at is not None else None,
            "fully_retained": phase(high_at, release_at - 2) if high_at is not None and release_at is not None else None,
            "first_minute_after_release": phase(release_at, release_at + 60) if release_at is not None else None,
            "last_up_to_60s": phase(max(0, trial["seconds"] - 60), trial["seconds"]),
        }
    }


def qualification(mode, raw, trials):
    duration = 170 if mode == "short" else 3600
    expected_bytes = duration * 5 * MIB
    expected_rate = 5 * MIB * 8 / 1e6
    expected_order = (["embedded-fixed-before", "embedded-refresh", "embedded-fixed-after"]
                      if mode == "short" else ["embedded-refresh"])
    gates = {
        "expected_configuration": ([trial["policy"] for trial in trials] == expected_order and
                                   len({trial["client_config_sha256"] for trial in raw}) == 1),
        "payload_exact_with_continuous_progress": bool(trials) and all(
            trial["verified_bytes"] == trial["verified_window_bytes"] == expected_bytes and
            trial["zero_payload_windows"] == 0 and abs(trial["goodput_mbit_s"] / expected_rate - 1) <= 0.01
            for trial in trials),
        "ramp_and_release_observed": bool(trials) and all(
            trial["segments"]["fully_retained"] is not None and trial["before_ramp"] is not None and
            trial["before_ramp"]["go_live_mib"] < 192 and trial["before_ramp"]["go_soft_limit_mib"] == 192 and
            trial["final_native_sample"]["injected_retained_mib"] == 0 and
            trial["final_native_sample"]["go_live_mib"] <= trial["before_ramp"]["go_live_mib"] + 16 and
            trial["final_native_sample"]["charged_footprint_mib"] is not None for trial in trials),
    }
    candidate = next((trial for trial in trials if trial["policy"] == "embedded-refresh"), None)
    if candidate is None or not gates["ramp_and_release_observed"]:
        return gates
    controls = [trial for trial in trials if trial is not candidate]
    first = candidate["first_cap_increase_after_injection_s"]
    peak = max(row["go_soft_limit_mib"] for row in candidate["native_runtime_state_transitions"])
    final = candidate["final_native_sample"]["go_soft_limit_mib"]
    retained = candidate["segments"]["fully_retained"]
    late = candidate["segments"]["last_up_to_60s"]
    gates["bounded_budget_growth_and_decay"] = first is not None and 192 < peak <= 384 and final < peak
    gates["cpu_mean_below_50_during_pressure_and_late"] = (
        retained["cpu_mean_percent_one_core"] is not None and retained["cpu_mean_percent_one_core"] < 50 and
        late is not None and late["cpu_mean_percent_one_core"] is not None and late["cpu_mean_percent_one_core"] < 50
    )
    if mode == "short":
        gates["growth_precedes_fixed_control_gc_burst"] = first is not None and len(controls) == 2 and all(
            trial["first_sustained_gc_burst_after_injection_s"] is not None and
            first < trial["first_sustained_gc_burst_after_injection_s"] and
            retained["go_gc_cycles"] <= trial["segments"]["fully_retained"]["go_gc_cycles"] / 4
            for trial in controls)
    else:
        gates["budget_returns_to_base_by_end"] = final == 192
    return gates

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--mode", required=True, choices=("short", "long"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    trials = json.loads((args.run_dir / "report.json").read_text())
    measured = [summarize(row, args.run_dir / row["policy"] / "client.log") for row in trials]
    gates = qualification(args.mode, trials, measured)
    summary = {
        "scope": "owned macOS loopback Vision client using a disposable SDK and deterministic pointer-bearing Go slabs",
        "cpu_percent_unit": "percent of one logical CPU for the client process",
        "gc_runtime_cpu_scope": "Go runtime accounting includes idle GC workers; it is separate from measured process CPU",
        "trials": measured,
        "qualification": gates,
    }
    with args.output.open("x") as output:
        json.dump(summary, output, indent=2, allow_nan=False)
        output.write("\n")
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
