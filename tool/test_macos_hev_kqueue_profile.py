#!/usr/bin/env python3
"""Verify reactor polling diagnostics and suppression with the owned loopback probe."""

import argparse
import json
import os
from pathlib import Path
import subprocess


PREFIX = "HEV_KQUEUE_PROFILE="
MARKERS = (
    "PASS bulk integrity: 8 MiB download",
    "8 MiB upload",
    "PASS shipped HEV: IPv6 TCP exact target and nonce",
    "PASS shipped HEV: IPv6 UDP exact target and nonce",
    "PASS shipped HEV: packetFlow -> owned datagram bridge -> HEV TCP -> loopback SOCKS -> packetFlow; clean shutdown",
)


def run(probe, *, profile=False, skip_empty=False, restart=False):
    env = os.environ.copy()
    env.pop("FV_HEV_KQUEUE_PROFILE", None)
    env.pop("FV_HEV_KQUEUE_SKIP_EMPTY", None)
    if profile:
        env["FV_HEV_KQUEUE_PROFILE"] = "64"
    if skip_empty:
        env["FV_HEV_KQUEUE_SKIP_EMPTY"] = "1"
    command = [str(probe)]
    if restart:
        env["FLUTTER_VLESS_PACKET_MAILBOX"] = "1"
        command.extend(("--sustained-seconds", "60", "xray-limited", "5", "1460", "1", "4000"))
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=115 if restart else 30)
    assert result.returncode == 0, result.stdout
    if restart:
        assert "PASS sustained macOS HEV traffic, idle and restart" in result.stdout, result.stdout
        prefix = "MACOS_HEV_PERF="
        windows = [json.loads(line[len(prefix):]) for line in result.stdout.splitlines()
                   if line.startswith(prefix)]
        assert [row["phase"] for row in windows] == ["steady"] * 6 + ["idle_after_stop", "restarted"], windows
        ten_second_bytes = 5 * 1024 * 1024 * 10
        assert all(row["verified_bytes"] > 0 for row in windows[:6]), windows
        assert sum(row["verified_bytes"] for row in windows[:6]) == 6 * ten_second_bytes, windows
        assert [row["verified_bytes"] for row in windows[6:]] == [0, ten_second_bytes], windows
    else:
        for marker in MARKERS:
            assert marker in result.stdout, result.stdout
    return [json.loads(line[len(PREFIX):]) for line in result.stdout.splitlines() if line.startswith(PREFIX)]


def verify(report, *, skip_empty=False):
    assert report["schema"] == 1 and report["sample_stride"] == 64, report
    assert report["run_monotonic_ns"] > 0 and report["run_worker_cpu_ns"] > 0, report
    assert 0 <= report["idle_zero_deadline_polls"] <= report["nonblocking"]["polls"], report
    assert report["skip_empty_enabled"] == int(skip_empty), report
    suppressed = report["suppressed_nonblocking_polls"]
    assert type(suppressed) is int and 0 <= suppressed <= report["nonblocking"]["empty"], report
    assert skip_empty or suppressed == 0, report
    for kind in ("nonblocking", "blocking"):
        row = report[kind]
        assert row["polls"] > 0 and row["clock_failures"] == 0, row
        assert row["samples"] == row["polls"] // report["sample_stride"], row
        assert 0 <= row["sampled_empty"] <= min(row["empty"], row["samples"]), row
        assert 0 <= row["polls"] - row["empty"] - row["errors"] <= row["events"], row
        assert 0 <= row["sampled_empty_monotonic_ns"] <= row["sampled_monotonic_ns"], row
        assert 0 <= row["sampled_empty_worker_cpu_ns"] <= row["sampled_worker_cpu_ns"], row
    assert any(report[kind]["sampled_worker_cpu_ns"] > 0 for kind in ("nonblocking", "blocking")), report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--exercise-restart", action="store_true", help="Run the 60-second fixed-MSS fixture and its restart")
    args = parser.parse_args()
    probe = args.probe.resolve(strict=True)
    assert not run(probe)
    assert not run(probe, skip_empty=True)
    for skip_empty in (False, True):
        reports = run(probe, profile=True, skip_empty=skip_empty)
        assert len(reports) == 1, reports
        verify(reports[0], skip_empty=skip_empty)
        print(PREFIX + json.dumps(reports[0], separators=(",", ":")))
    print("PASS HEV kqueue default, opt-in and IPv4/IPv6 packet integrity")
    if args.exercise_restart:
        reports = run(probe, profile=True, skip_empty=True, restart=True)
        assert len(reports) == 2, reports
        for report in reports:
            verify(report, skip_empty=True)
            assert report["suppressed_nonblocking_polls"] > 0, report
            print(PREFIX + json.dumps(report, separators=(",", ":")))
        print("PASS HEV kqueue suppression through sustained traffic, stop and restart")


if __name__ == "__main__":
    main()
