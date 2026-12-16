"""Same-run diagnostic pairs for Mac UDP pilots/hours. Never adjust a CPU gate.

python3 -B tool/fixtures/intel_attribution/hour_match.py RUN_DIRECTORY [ARTIFACT_DIRECTORY ...]
Positive deltas mean the upper quartile of the selected factor used more CPU.
Pairs can share a host and short-term dynamics. Counts are not independent trials.
"""
import argparse
from bisect import bisect_right
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median

from intel_history import require
from soak_peak import annotate, quiet
from udp_soak import enrich, gather_receipt, interval_gate
from udp_spike import aligned_windows, intervals, records
from udp_video import SOAK_PROFILES, validate


OFFSETS = (-5, -1, 0, 1, 5)
DELTAS = ("hev_pct", "non_hev_pct", "process_system_pct", "origin_pct", "client_pct",
          "reads", "heads", "group_scalar", "socket_us", "hash_us", "late_overlap_ms")
EVENT = """sample start_s end_s dt cpu_pct hev_pct non_hev_pct process_system_pct origin_pct client_pct
sent received reads heads group_scalar mb_one socket_us hash_us late_overlap_ms reader_ms spill_sent
guard_waits gather_calls gather_joined gather_extra gather_ns new_max_ns initial_singletons_approx""".split()


def pairs(rows, kind):
    """High versus low quartile, same nominal minute, disjoint rows, no selection on CPU."""
    require(kind in ("reads", "cost"), "unknown matching factor")
    valid = [r for r in rows if quiet(r) and r["start_s"] >= 60 and r["work_samples"] >= 3
             and all(r.get(k) and 0 < r[k] < math.inf for k in ("reads", "socket_us", "hash_us"))]
    n = len(valid)//4
    if n < 2:
        return []
    ordered = sorted(valid, key=lambda d: d[kind])
    low, high = ordered[:n], ordered[-n:]
    choices = []
    for a in high:
        for b in low:
            i, j = a["sample"]-1, b["sample"]-1
            if a[kind] <= b[kind] or i//60 != j//60 or a["cycles"] != b["cycles"] or abs(i-j) < 3:
                continue
            # Relative to the low-factor window. Match actual offered AND
            # verified rates, even if a catch-up is in progress.
            terms = [abs(a[k]*b["dt"]/b[k]/a["dt"]-1)/.02 for k in ("sent", "received")]
            terms.append(abs(a["late_overlap_ms"]-b["late_overlap_ms"])/150)
            if kind == "reads":
                terms.extend(abs(a[k]/b[k]-1)/.2 for k in ("socket_us", "hash_us"))
            else:
                terms.extend(abs(a[k]-b[k])/.02 for k in ("reads", "heads"))
            # Decimal percentage calipers can straddle 1 by a few ULPs.
            # This tolerance applies only to matching, never to the CPU gate.
            if max(terms) <= 1 + 1e-12:
                choices.append((sum(terms), i, j))
    selected, seen = [], set()
    for _, i, j in sorted(choices):
        if i not in seen and j not in seen:
            selected.append((i, j))
            seen.update((i, j))
    return selected


def match(rows, kind):
    require(all(i == d["sample"] for i, d in enumerate(rows, 1)), "misnumbered CPU samples")
    anchors = pairs(rows, kind)
    if not anchors:
        return dict(n=0)

    def valid(i, offset):
        if not 0 <= i+offset < len(rows):
            return False
        shifted = rows[i+offset]
        return quiet(shifted) and shifted["start_s"] >= 60 and all(
            abs(shifted[k] - rows[i][k] - offset) <= .1 for k in ("start_s", "end_s"))

    def diff(key, offset=0, selected=anchors):
        values = [rows[a+offset][key] - rows[b+offset][key] for a, b in selected
                  if valid(a, offset) and valid(b, offset)]
        return dict(n=len(values), median=median(values), positive=sum(v > 0 for v in values)) if values else None

    # Alongside all available lags, repeat with identical pairs at every lag
    # and exclude offsets landing on the opposite anchor in the same pair.
    common = [(a, b) for a, b in anchors if abs(a-b) not in OFFSETS and all(
        valid(a, offset) and valid(b, offset) for offset in OFFSETS)]
    return dict(n=len(anchors), cpu_shift={i: diff("cpu_pct", i) for i in OFFSETS},
                common_shift={i: diff("cpu_pct", i, common) for i in OFFSETS},
                deltas={k: diff(k) for k in DELTAS})


def decorate(rows, frames, controls, retry):
    # Avoid a quadratic scan of the hour's independent ticker log.
    annotate(rows, frames, [])
    late = [(c["due"], c["to"]) for c in controls if c["kind"] == "late_tick"]
    require(all(a < b and (not i or late[i-1][1] <= a) for i, (a, b) in enumerate(late)),
            "invalid host ticker clock")
    ends = [b for a, b in late]
    for d, a, b in zip(rows, frames, frames[1:]):
        index = bisect_right(ends, a["time"])
        overlap = 0.
        while index < len(late) and late[index][0] < b["time"]:
            due, end = late[index]
            overlap += min(end, b["time"]) - max(due, a["time"])
            index += 1
        d["late_overlap_ms"] = 1000*overlap
        if d["read8_packets"]:
            d["reads"] = d["read8_calls"]/d["read8_packets"]
            d["heads"] = d["queue_heads"]/d["read8_packets"]
        if d["socket_us"] and d["hash_us"]:
            d["cost"] = math.sqrt(d["socket_us"]*d["hash_us"])
        if retry:
            for k in retry:
                if k != "gather_max":
                    d[k] = b["go"][k] - a["go"][k]
            # This cumulative maximum cannot reconstruct a per-interval max.
            d["new_max_ns"] = b["go"]["gather_max"] if b["go"]["gather_max"] > a["go"]["gather_max"] else None
        # A joined singleton became a multi. The pending read and separate
        # atomics can straddle a sample. Never use this estimate as a gate.
        multi = b["go"]["read8_multi"] - a["go"]["read8_multi"]
        d["initial_singletons_approx"] = d["read8_calls"] - multi + d.get("gather_joined", 0)


def events(rows, windows, total):
    peak = max(rows, key=lambda d: d["cpu_pct"])
    for i, d in enumerate(rows):
        if d is not peak and d["cpu_pct"] < 50:
            continue
        s, t = d["start_s"], d["end_s"]
        w = next(w for w in windows if w["elapsed_s"] >= t)
        require(s >= w["elapsed_s"]-w["seconds"]-1e-6, "CPU interval crosses video window")
        # Only bins wholly enclosed in this sample. A short tail may contain
        # none. A maximum gap anywhere in its 5 s window is context only.
        lo, hi = math.ceil(s*10), math.floor(t*10)
        lo += lo/10 < s
        hi -= hi/10 > t
        yield dict({k: d.get(k) for k in EVENT}, window=w["window"], window_cpu_pct=w["remaining_cpu_pct"],
                   window_max_gap_ms=w["max_gap_ms"], window_max_send_gap_ms=w["max_send_gap_ms"],
                   gc_completed_nearby=[v["cycles"] for v in rows[max(0, i-1):i+2]],
                   gc_stw_nearby=[v["gc_pause_observations"] for v in rows[max(0, i-1):i+2]],
                   full_bins=max(0, hi-lo), min_sent_100ms=min(total["sent_by_100ms"][lo:hi], default=None),
                   min_received_100ms=min(total["received_by_100ms"][lo:hi], default=None))


def analyze(folder):
    source = json.loads((folder/"fanout-soak.json").read_bytes())
    trial, = json.loads((folder/"fanout-video.json").read_bytes())
    profile = source["profile"]
    seconds, family = SOAK_PROFILES[profile]
    arch = (folder/"runner.txt").read_text().splitlines()[0]
    require(arch in ("x86_64", "arm64") and trial["mode"] == family+"-guard" and trial["soak"] == profile,
            "wrong profile or architecture")
    raw = (folder/f"fanout-video-{family}-guard.log").read_bytes()
    require(sha256(raw).hexdigest() == source["log_sha256"] == trial["sha256"], "source hash")
    log = raw.decode()
    frames, windows = records(log, "FV_SPIKE="), records(log, "FV_UDP_VIDEO_WINDOW=")
    total, = records(log, "FV_UDP_VIDEO=")
    require(total == trial["total"] and all(
        len(total[k+"_by_100ms"]) == (seconds+90)*10 and sum(total[k+"_by_100ms"]) == total[k]
        and all(type(n) is int and n >= 0 for n in total[k+"_by_100ms"]) for k in ("sent", "received")),
            "unmatched volume")
    host = (folder/"fanout-spike-control.log").read_bytes()
    controls = records(host.decode(), "")
    regular = [v for v in controls if v["kind"] != "late_tick"]
    rows = list(intervals(frames, regular, total))
    enrich(frames, rows)
    for _ in aligned_windows(rows, windows, regular):
        pass  # Exhaust the alignment checks including the final tail.
    active = rows[:-3]
    retry = gather_receipt(frames, "-gather-" in profile)
    require(retry == source.get("gather"), "gather receipt mismatch")
    decorate(active, frames, controls, retry)
    peak = max(active, key=lambda d: d["cpu_pct"])
    receipt = source["overview"]["active"]
    require(peak["cpu_pct"] == receipt["peak_pct"] and peak["end_s"] == receipt["peak_end_s"], "peak mismatch")
    issues = validate(windows, total, delivery="channel", seconds=seconds) + interval_gate(rows, seconds)
    require(all(i in source["issues"] for i in issues) and source["passed"] is (not source["issues"]),
            "source decision mismatch")
    # Keep peaks and failed gates, but never shift across missing ticks.
    complete = "incomplete one-second clock" not in issues
    return dict(arch=arch, profile=profile, source_passed=source["passed"], log_sha256=source["log_sha256"],
                control_sha256=sha256(host).hexdigest(), complete_clock=complete,
                lost=total["lost"], rate=total["mbit_s"], peak=peak["cpu_pct"],
                ge50=sum(d["cpu_pct"] >= 50 for d in active), gather=retry,
                events=list(events(active, windows, total)),
                fragmentation=match(active, "reads") if complete else None,
                fixed_cost=match(active, "cost") if complete else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    folders = []
    for path in parser.parse_args().paths:
        folders.extend([path] if (path/"runner.txt").exists() else sorted(f.parent for f in path.glob("*/runner.txt")))
    require(folders, "no completed artifacts")
    print(json.dumps([analyze(f) for f in folders], indent=2, allow_nan=False))
