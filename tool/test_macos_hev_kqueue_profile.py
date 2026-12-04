#!/usr/bin/env python3
"""Verify the opt-in reactor report with the ordinary owned loopback probe."""

import argparse
import json
import os
from pathlib import Path
import subprocess


PREFIX = "HEV_KQUEUE_PROFILE="
MARKERS = (
    "PASS bulk integrity: 8 MiB download",
    "PASS shipped HEV: IPv6 TCP exact target and nonce",
    "PASS shipped HEV: IPv6 UDP exact target and nonce",
    "PASS shipped HEV: packetFlow -> owned datagram bridge -> HEV TCP -> loopback SOCKS -> packetFlow; clean shutdown",
)


def run(probe, enabled):
    env = os.environ.copy()
    env.pop("FV_HEV_KQUEUE_PROFILE", None)
    if enabled:
        env["FV_HEV_KQUEUE_PROFILE"] = "64"
    result = subprocess.run([str(probe)], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=30)
    assert result.returncode == 0, result.stdout
    for marker in MARKERS:
        assert marker in result.stdout, result.stdout
    return [json.loads(line[len(PREFIX):]) for line in result.stdout.splitlines()
            if line.startswith(PREFIX)]


def verify(report):
    assert report["schema"] == 1 and report["sample_stride"] == 64, report
    assert report["run_monotonic_ns"] > 0 and report["run_worker_cpu_ns"] > 0, report
    assert 0 <= report["idle_zero_deadline_polls"] <= report["nonblocking"]["polls"], report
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
    args = parser.parse_args()
    probe = args.probe.resolve(strict=True)
    assert not run(probe, enabled=False)
    reports = run(probe, enabled=True)
    assert len(reports) == 1, reports
    verify(reports[0])
    print(PREFIX + json.dumps(reports[0], separators=(",", ":")))
    print("PASS HEV kqueue instrumentation activation and numeric report")


if __name__ == "__main__":
    main()
