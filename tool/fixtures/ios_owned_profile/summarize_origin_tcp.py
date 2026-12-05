#!/usr/bin/env python3
"""Summarize artifacts from the owned iPhone origin and its separate TCP flow."""
import argparse
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import statistics

from ios_owned_traffic import BLOCKS_PER_SECOND, BLOCK_SIZE

WINDOW_BYTES = 5 * BLOCKS_PER_SECOND * BLOCK_SIZE


def stats(values):
    if not values:
        return None
    values = sorted(values)
    return {
        "minimum": values[0], "median": statistics.median(values), "maximum": values[-1],
        "p95": values[math.ceil(0.95 * len(values)) - 1],
    }


def read_rows(path):
    if not path.exists():
        return []
    with path.open() as file:
        return [json.loads(line) for line in file if line.endswith("\n") and line.strip()]


def numeric_windows(rows):
    by_phase = defaultdict(list)
    for row in rows:
        if "window_phase_id" in row:
            by_phase[row["window_phase_id"]].append(row)
    summaries = []
    for phase_id, windows in sorted(by_phase.items()):
        last = windows[-1]
        seconds = sum(row["window_s"] for row in windows)
        write_seconds = sum(row["write_calls_total_s"] for row in windows)
        recent = windows[-12:]
        recent_seconds = sum(row["window_s"] for row in recent)
        summaries.append({
            "phase_id": phase_id, "windows": len(windows), "latest_written_bytes": last["total_written_bytes"],
            "latest_elapsed_s": last["elapsed_s"], "cumulative_mbit_s": 8 * last["total_written_bytes"] / last["elapsed_s"] / 1e6,
            "window_mbit_s": stats([WINDOW_BYTES * 8 / row["window_s"] / 1e6 for row in windows]),
            "recent_12_windows_mbit_s": len(recent) * WINDOW_BYTES * 8 / recent_seconds / 1e6,
            "recent_12_windows_elapsed_s": recent_seconds,
            "max_write_gap_s": max(row["maximum_write_gap_s"] for row in windows),
            "windows_with_write_gap_ge_1s": sum(row["maximum_write_gap_s"] >= 1 for row in windows),
            "max_write_call_s": max(row["maximum_write_call_s"] for row in windows),
            "share_of_time_in_write": write_seconds / seconds,
        })
    return summaries


def tcp_flows(rows):
    flows = defaultdict(list)
    for row in rows:
        if "flow_id" in row:
            flows[row["flow_id"]].append(row)
    reports = []
    for samples in flows.values():
        paired = [row for row in samples if "delta_bytes_out" in row and "delta_nettop_retx" in row]
        byte_sum = sum(row["delta_bytes_out"] for row in paired)
        retx_sum = sum(row["delta_nettop_retx"] for row in paired)
        reports.append({
            "samples": len(samples), "paired_samples": len(paired), "first_wall_time_ms": samples[0]["wall_time_ms"],
            "last_wall_time_ms": samples[-1]["wall_time_ms"],
            "paired_bytes_out": byte_sum, "paired_tx_retransmit_bytes": retx_sum,
            "paired_tcp_tx_retransmit_share": retx_sum / byte_sum if byte_sum else None,
            "rtt_avg_ms": stats([row["rtt_avg_us"] / 1e3 for row in samples if "rtt_avg_us" in row]),
            "send_window": stats([row["send_window"] for row in samples if "send_window" in row]),
            "receive_size": stats([row["receive_size"] for row in samples if "receive_size" in row]),
        })
    return reports


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    source_rows = read_rows(args.run_dir / "receipts.jsonl")
    tcp_rows = read_rows(args.run_dir / "peer-tcp-periodic.jsonl")
    report = {
        "source_terminal_rows": [row for row in source_rows if "phase_id" in row],
        "source_windows": numeric_windows(source_rows),
        "underlay_tcp_flows": tcp_flows(tcp_rows),
        "peer_stopped": {"fixture_stopped": 1} in source_rows,
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        with args.output.open("x") as file:
            file.write(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
