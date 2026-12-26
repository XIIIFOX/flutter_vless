"""Run instrumented UDP boundaries only on a fresh Windows Actions VM."""

import argparse
import json
from pathlib import Path
import shutil

from compare_udp_workers import COMMON, SOURCE
import release_ipv6_udp as udp
import report_udp_events as events
import tun_trace


def stage(base, root, flavor):
    udp.verify_release(base)
    manifest = json.loads((root / "manifest.json").read_bytes())
    source = dict(SOURCE)
    rings = {"trace": 8 * 2**20, "trace-small": 2**20}
    expected = tun_trace.NORMAL_HASHES
    if flavor == "probe":
        source["go_version"] = "go1.27.5"
        rings = {"probe": 2**20}
        expected = {"probe": tun_trace.PROBE_HASH}
        udp.require(manifest.get("queue_slots") == 4096, "Unexpected probe queue")
    udp.require(manifest.get("success") is True and manifest.get("published") is False
                and all(manifest.get(k) == v for k, v in source.items() if k != "overlay_sha256")
                and manifest.get("ring_bytes") == rings and manifest.get("sha256") == expected,
                "Unrecognized instrumentation")
    worker = root / flavor / "tun2socks.exe"
    udp.require(not worker.is_symlink() and udp.digest(worker) == tun_trace.HASHES[flavor],
                "Wrong trace image")
    output = root / ("trial-1-" + flavor)
    output.mkdir()
    for name in COMMON:
        shutil.copyfile(base / name, output / name)
    shutil.copyfile(worker, output / "tun2socks.exe")
    udp.verify_release(output, flavor)
    return output


def recovery(report):
    """Negative control only. Never change the original UDP verdict."""
    events.check_receipt(report)
    udp.require(report["tun_build"] == "probe" and report["seconds"] == 180
                and report["sink_mib"] == 2 and report["delayed_reads"],
                "Only the isolated 1 MiB probe can exercise the deadline")
    trace = report["trace"]
    waits = trace["waits"]
    udp.require(len(waits) <= 128 and all(
        0 <= w["id"] < report["planned"] and w["us"] >= 1000 and w["outcome"] in ("allocated", "overflow")
        for w in waits), "Invalid or incomplete probe waits")
    lost = report["first_lost_ranges"]
    expired = [w["id"] for w in waits if w["outcome"] == "overflow" and w["us"] >= 650000]
    recovered = [w["id"] for w in waits if w["outcome"] == "allocated"]
    exact = (tun_trace.boundaries(report)["overflow_matches_missing"]
             and trace["ranges"]["io_error"] == lost and report["planned"] == report["sent"]
             and all(any(a <= i < b for a, b in lost) for i in expired))
    # Account for the loss in each timed-out TCP challenge and nowhere
    # else. Leave four seconds for a scheduled side reply to begin.
    confined = all(any(t * udp.RATE <= a < b <= (t + 6) * udp.RATE for t in (50, 110))
                   for a, b in lost)
    rearmed = bool(lost and any(i >= lost[-1][1] for i in recovered))
    tail = report["received_100ms"][1500:1800]
    rate = sum(tail) * udp.SIZE * 8 / 30e6
    resumed = bool(expired and exact and confined and rearmed and not report["delivery_success"]
                   and not report["success"] and report["cleanup"] and report["same_association"]
                   and report["coverage"] and report["timing"]["complete"] and rate >= 41.93
                   and min(tail) > 0 and report["max_gap_ms"] < 1000)
    return dict(deadline_ids=expired, successful_retries=recovered, exact_ids=exact,
                confined=confined, rearmed=rearmed, tail_mbps=rate, recovery_verified=resumed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--seconds", type=int, required=True, choices=(180, 720, 3600))
    parser.add_argument("--worker", required=True, choices=tuple(tun_trace.HASHES))
    parser.add_argument("--delayed-reads", action="store_true")
    args = parser.parse_args()
    base = args.directory.resolve()
    udp.require_host(base)
    if args.worker == "probe":
        udp.require(args.seconds == 180 and args.delayed_reads, "Probe requires its own 180 s scenario")
    folder = stage(base, base.with_name("tun-udp-trace"), args.worker)
    # Keep the application socket at 2 MiB on both machines. Only the
    # diagnostic ring size differs. Neither image qualifies a release.
    result = udp.trial(folder, args.seconds, 2, "sweep", "native", args.worker, delayed_reads=args.delayed_reads)
    udp.verify_release(base)
    if args.worker == "probe":
        verdict = recovery(result)
        (folder / "pressure-recovery.json").write_text(json.dumps(verdict), encoding="utf-8")
        print("Diagnostic only. Original delivery verdict:", result["delivery_success"], verdict)
        udp.require(verdict["recovery_verified"], "Deadline not exercised or recovery failed")
    elif not result["success"]:
        raise SystemExit(1)
