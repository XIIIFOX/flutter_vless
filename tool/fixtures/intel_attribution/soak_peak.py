"""Reproduce the raw Mac UDP peak against same-run quiet controls. No CPU adjustment.

python3 -B soak_peak.py ARTIFACT_DIR [ARTIFACT_DIR ...] > build/peak.json
Controls match 1 s windows after the first minute (±10% duration, ±2% both
packet rates), with no injected stalls, guard waits or spill. The nested
sensitivity check also matches GC-cycle count and both fixed costs (±25%).
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median

from intel_history import require
from udp_soak import enrich, interval_gate, sender_receipt
from udp_spike import aligned_windows, intervals, records
from udp_video import SOAK_PROFILES, group_receipt, guard_receipt, read8_receipt, validate


METRICS = """cpu_pct hev_pct non_hev_pct process_system_pct origin_pct client_pct
socket_us hash_us work_samples late_overlap_ms sent received mbit_s per_packet_us
read8_calls packets_per_read group_scalar mb_one mb_eight_plus queue_heads queue_empty
runnable_observations runnable_ge_1048576ns go_allocated cycles gc_ms assist_ms
gc_pause_observations reader_ms guard_waits spill_sent""".split()


def annotate(data, frames, controls):
    late = [c for c in controls if c["kind"] == "late_tick"]
    for i, (d, a, b) in enumerate(zip(data, frames, frames[1:]), 1):
        for k in ("read8_calls", "group_scalar", "mb_one", "mb_eight_plus", "queue_empty"):
            d[k] = b["go"][k] - a["go"][k]
            require(d[k] >= 0, "counter reset: " + k)
        d["sample"] = i
        # The independent ticker records gaps >40 ms. Count only the part
        # after its deadline within these exact edges. This is not CPU time.
        d["late_overlap_ms"] = 1000 * sum(max(0, min(b["time"], c["to"]) - max(a["time"], c["due"]))
                                          for c in late)
        # ReadMultiBuffer calls include the pending read. These ratios are
        # descriptive. Counters do not have atomic common snapshot boundaries.
        d["packets_per_read"] = d["read8_packets"]/d["read8_calls"] if d["read8_calls"] else None
        d["per_packet_us"] = d["cpu_pct"]*1e4*d["dt"]/d["received"] if d["received"] else None


def quiet(d):
    return (.9 <= d["dt"] <= 1.1 and d["sample"] > 60 and d["state"] == "transfer"
            and d["reader_context"] == "steady" and d["sent"] and d["received"]
            and not any(d[k] for k in ("guard_waits", "guard_resumed", "guard_ns",
                                       "spill_sent", "spill_pending", "spill_seen")))


def compare(data):
    peak = max(data, key=lambda r: r["cpu_pct"])  # includes the fractional end
    baseline = [r for r in data if r is not peak and quiet(peak) and quiet(r)
                and all(abs((r[k]/r["dt"])/(peak[k]/peak["dt"])-1) <= .02 for k in ("sent", "received"))]
    host = [r for r in baseline if r["cycles"] == peak["cycles"] and min(r["work_samples"], peak["work_samples"]) >= 3
            and all(peak[k] and r[k] and abs(r[k]/peak[k]-1) <= .25 for k in ("socket_us", "hash_us"))]

    def summary(rows):
        if not rows:
            return dict(n=0)
        values = {k: sorted(d[k] for d in rows if d[k] is not None) for k in METRICS}
        return dict(n=len(rows), median={k: median(v) for k, v in values.items() if v},
                    p95={k: v[math.ceil(.95*len(v))-1] for k, v in values.items() if v},
                    higher={k: sum(x > peak[k] for x in v) for k, v in values.items() if v and peak[k] is not None})

    # Check the pattern away from this incident. Sort by batch density,
    # never by CPU. Native heads count sends, not scheduler wakeups.
    other = sorted([d for d in baseline if abs(d["sample"]-peak["sample"]) > 5 and d["packets_per_read"]],
                   key=lambda r: r["packets_per_read"])
    n = len(other)//4
    return dict(sample=peak["sample"], cpu_pct=peak["cpu_pct"], cpu_failed=peak["cpu_pct"] >= 50,
                signed_margin_us=(peak["cpu_pct"]-50)*peak["dt"]*1e4,
                neighborhood=[{k: d[k] for k in ["sample", "start_s", "end_s", "dt", *METRICS]}
                              for d in data if abs(d["sample"]-peak["sample"]) <= 2],
                quiet=summary(baseline), matched_controls=summary(host),
                sparse=summary(other[:n]), dense=summary(other[len(other)-n:]))


def report(folder):
    source = json.loads((folder/"fanout-soak.json").read_bytes())
    trial, = json.loads((folder/"fanout-video.json").read_bytes())
    seconds, family = SOAK_PROFILES[source["profile"]]
    arch = (folder/"runner.txt").read_text().splitlines()[0]
    require(arch in ("x86_64", "arm64") and trial["mode"] == family+"-guard", "unsupported run")
    raw = (folder/f"fanout-video-{family}-guard.log").read_bytes()
    require(source["log_sha256"] == sha256(raw).hexdigest() == trial["sha256"], "raw log hash")
    log = raw.decode()
    frames, windows = records(log, "FV_SPIKE="), records(log, "FV_UDP_VIDEO_WINDOW=")
    total, = records(log, "FV_UDP_VIDEO=")
    require(total == trial["total"] and total["lost"] == 0, "requires verified delivery")
    for key, check in (("read8", read8_receipt), ("group", group_receipt)):
        require(check(frames, "guard", total) == trial[key], key + " mismatch")
    require(guard_receipt(frames, "guard", trial["group_comparison"]) == trial["guard"], "guard mismatch")
    sender_receipt(log, seconds, windows, total)
    host = (folder/"fanout-spike-control.log").read_bytes()
    controls = records(host.decode(), "")
    data = list(intervals(frames, controls, total))
    enrich(frames, data)
    aligned = list(aligned_windows(data, windows, controls))
    issues = validate(windows, total, delivery="channel", seconds=seconds) + interval_gate(data, seconds)
    require(all(i.startswith(("CPU limit", "mean CPU")) and i in source["issues"] for i in issues)
            and source["passed"] is (not source["issues"]), "unexpected clock, delivery or source gate")
    active = data[:-3]
    annotate(active, frames, controls)
    result = compare(active)
    end = active[result["sample"]-1]["end_s"]
    receipt = source["overview"]["active"]
    require(result["cpu_pct"] == receipt["peak_pct"] and end == receipt["peak_end_s"]
            and (not result["cpu_failed"] or not source["passed"]), "unmatched absolute peak")
    window = next(w for w in aligned if w["end_s"] >= end)
    return dict(arch=arch, profile=source["profile"], log_sha256=source["log_sha256"],
                control_sha256=sha256(host).hexdigest(), source_passed=source["passed"],
                rate=total["mbit_s"], lost=total["lost"], window=window["window"], window_cpu_pct=window["cpu_pct"],
                window_max_gap_ms=window["max_gap_ms"], **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    print(json.dumps([report(f) for f in parser.parse_args().folders], indent=2, allow_nan=False))
