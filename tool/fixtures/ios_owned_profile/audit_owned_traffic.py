#!/usr/bin/env python3
"""Compare the origin's bounded writes with the iPhone's separate exact receiver."""
import argparse
import json
import math
import os
from pathlib import Path

from ios_owned_traffic import BLOCKS_PER_SECOND, BLOCK_SIZE, PHASES, PHASE_SEQUENCE

TARGET_MBIT_S = BLOCKS_PER_SECOND * BLOCK_SIZE * 8 / 1e6


def rate_within_target(value):
    return abs(value - TARGET_MBIT_S) <= TARGET_MBIT_S * 0.01


def read_receipts(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def device_duration(row):
    started, first, finished = (row.get(field) for field in ("transferStartedAt", "firstBodyAt", "transferEndedAt"))
    if (all(type(value) in (int, float) and math.isfinite(value) for value in (started, first, finished)) and
        0 <= started <= first < finished):
        return finished - first
    return None


def audit(mode, server_path, device_paths, reconnect_server_path=None):
    phases = PHASE_SEQUENCE[mode]
    primary_rows = read_receipts(server_path)
    reconnect_rows = read_receipts(reconnect_server_path) if reconnect_server_path is not None else []
    rows = primary_rows + reconnect_rows
    phase_rows = [row for row in rows if "phase_id" in row]
    reports = []
    for phase in phases:
        phase_id, seconds = PHASES[phase]
        expected = seconds * BLOCKS_PER_SECOND * BLOCK_SIZE
        matching = [row for row in phase_rows if row["phase_id"] == phase_id]
        server = matching[0] if len(matching) == 1 else {}
        peer_exact = (server.get("offered_bytes") == expected and server.get("written_bytes") == expected and
                      server.get("status") == 0)
        device_path = device_paths.get(phase)
        device = json.loads(device_path.read_text()) if device_path is not None and device_path.exists() else {}
        device_exact = (device.get("verifiedBytes") == expected and device.get("phase") == phase and
                        device.get("stage") == "complete" and device.get("disconnected") is True)
        phone_bytes = device.get("verifiedBytes")
        phone_seconds = device_duration(device)
        peer_mbit = server.get("mbit_s")
        phone_mbit = phone_bytes * 8 / phone_seconds / 1e6 if phone_seconds and type(phone_bytes) is int else None
        windows = [row for row in rows if row.get("window_phase_id") == phase_id]
        window_bytes = 5 * BLOCKS_PER_SECOND * BLOCK_SIZE
        windows_verify = ([row.get("total_written_bytes") for row in windows] ==
                          list(range(window_bytes, expected + 1, window_bytes)) and
                          all(row.get("window_s", 0) > 0 for row in windows))
        window_rates = [window_bytes * 8 / row["window_s"] / 1e6 for row in windows if row.get("window_s", 0) > 0]
        reports.append({
            "phase": phase,
            "server_run": ("independent_reconnect" if phase == "reconnect" and
                           (mode == "reconnect" or reconnect_server_path is not None) else "primary"),
            "target_seconds": seconds, "target_mbit_s": TARGET_MBIT_S, "expected_bytes": expected,
            "server_written_bytes": server.get("written_bytes"), "phone_verified_bytes": phone_bytes,
            "server_status": server.get("status"), "phone_stage": device.get("stage"),
            "phone_disconnected": device.get("disconnected"),
            "server_exact": peer_exact, "phone_exact_and_disconnected": device_exact,
            "server_seconds": server.get("duration_s"), "phone_first_body_to_end_s": phone_seconds,
            "server_mbit_s": peer_mbit, "phone_mbit_s": phone_mbit,
            "server_maximum_write_gap_s": server.get("maximum_write_gap_s"),
            "server_windows": len(windows), "server_windows_verified": windows_verify if windows else None,
            "server_windows_below_target": sum(rate < TARGET_MBIT_S * 0.99 for rate in window_rates) if windows else None,
            "server_maximum_write_call_s": max((row["maximum_write_call_s"] for row in windows), default=None),
            "phone_maximum_body_gap_s": device.get("maximumBodyGap"),
            "phone_request_to_end_s": (device["transferEndedAt"] - device["transferStartedAt"] if phone_seconds else None),
            "both_within_one_percent": (rate_within_target(peer_mbit) and rate_within_target(phone_mbit)
                                        if peer_exact and device_exact and peer_mbit is not None and phone_mbit is not None else None),
        })
    server_runs = [primary_rows] if reconnect_server_path is None else [primary_rows, reconnect_rows]
    peer_ready = all(run.count({"peer_ready": 1}) == 1 for run in server_runs)
    peer_stopped = all(run.count({"fixture_stopped": 1}) == 1 for run in server_runs)
    expected_order = [PHASES[phase][0] for phase in phases] == [row["phase_id"] for row in phase_rows]
    if reconnect_server_path is not None:
        expected_order &= ([row["phase_id"] for row in primary_rows if "phase_id" in row] == [PHASES["first"][0]] and
                           [row["phase_id"] for row in reconnect_rows if "phase_id" in row] == [PHASES["reconnect"][0]])
    return {
        "mode": mode, "peer_ready": peer_ready, "peer_stopped": peer_stopped, "expected_phase_order": expected_order,
        "independent_reconnect_peer": reconnect_server_path is not None or mode == "reconnect",
        "exact_transfer_confirmed": (peer_ready and peer_stopped and expected_order and
                                    all(row["server_exact"] and row["phone_exact_and_disconnected"] for row in reports)),
        "phases": reports,
    }


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=tuple(PHASE_SEQUENCE), required=True)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--reconnect-server", type=Path, help="Separate origin receipt after the initial soak stopped")
    parser.add_argument("--smoke", type=Path)
    parser.add_argument("--first", type=Path)
    parser.add_argument("--reconnect", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.reconnect_server is not None and (args.mode != "soak" or args.reconnect_server.resolve() == args.server.resolve()):
        parser.error("--reconnect-server requires soak mode and a distinct server receipt")
    report = audit(args.mode, args.server, {phase: getattr(args, phase) for phase in PHASES}, args.reconnect_server)
    with args.output.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    raise SystemExit(0 if report["exact_transfer_confirmed"] else 1)


if __name__ == "__main__":
    main()
