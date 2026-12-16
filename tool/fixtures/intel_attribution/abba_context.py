"""Reproduce the two Mac ABBA campaigns. Print numeric, relative-clock context only.

python3 -B tool/fixtures/intel_attribution/abba_context.py build/dec16-udp/gh-sustained/49708357426
"""
import argparse
from bisect import bisect_right
from itertools import accumulate
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from intel_history import require
from udp_abba import MANIFEST, digest, restore
from udp_path import reconcile, udp_full
from udp_soak import enrich, gather_receipt, interval_gate
from udp_spike import aligned_windows, intervals, records
from udp_video import validate


DELTA = ("cpu_pct", "peak_pct", "ge50", "read8_calls", "group_scalar", "socket_us", "hash_us")


def loss_context(t, path, read, g, late):
    """A host-wide UDP counter corroborates a boundary, not a particular socket."""
    tx = list(accumulate(t["sent_by_100ms"]))
    rx = list(accumulate(t["received_by_100ms"]))
    require(len(tx) == len(rx) and tx[-1] == t["sent"] and rx[-1] == t["received"], "bad loss bins")
    first, last = t["first_missing"], t["last_missing"]
    lo, hi = bisect_right(tx, first), bisect_right(tx, last)
    span = (lo/10, (hi+1)/10)
    outbound = path["xray"]["outbound>>>loopback>>>traffic>>>downlink"]
    relay = path["xray"]["inbound>>>hev>>>traffic>>>downlink"]
    matched = (read == t["received"] and outbound == read*1280 and relay == read*1290
               and path["matched_egress"] and g["queue_queued"] == g["queue_popped"]
               and g["spill_seen"] == g["spill_sent"] and not g["spill_pending"])
    return dict(first_missing=first, last_missing=last, ranges=t["missing_ranges"],
                send_bin_span_s=span, backlog_before_bin=tx[lo-1]-rx[lo-1] if lo else 0,
                late_tick_overlap_ms=1000*sum(max(0, min(b, span[1])-max(a, span[0])) for a, b in late),
                read8_payloads=read, xray_bytes=outbound, relay_bytes=relay,
                hev_payloads=path["hev_packets"]-t["control_packets"], matched_after_read=matched,
                queue_queued=g["queue_queued"], queue_popped=g["queue_popped"],
                spill_sent=g["spill_sent"], spill_seen=g["spill_seen"],
                host_udp_full_delta=path["udp_full_buffer_delta"], host_matches_loss=path["matches_missing_ids"])


def peak_context(active, aligned):
    top = max(active, key=lambda x: x["cpu_pct"])
    hot = [v for v in active if v["cpu_pct"] >= 50]
    return dict(peak_pct=top["cpu_pct"], peak_end_s=top["end_s"], peak_ms=top["dt"]*1000,
                peak_verified=top["received"], peak_host_samples=top["work_samples"], ge50=len(hot),
                hot_no_gc_guard_spill_pause=sum(not (v["cycles"] or v["guard_waits"] or
                    v["spill_sent"] or v["reader_ms"]) for v in hot),
                peak_ge900ms_pct=max(v["cpu_pct"] for v in active if v["dt"] >= .9),
                peak_ge4s_pct=max(v["cpu_pct"] for v in aligned if v["seconds"] >= 4))


def summarize(folder, arm):
    source = json.loads((folder/"fanout-soak.json").read_bytes())
    video, = json.loads((folder/"fanout-video.json").read_bytes())
    stem = "fanout-video-ipv4-guard"
    raw = folder/(stem+".log")
    require(digest(raw) == source["log_sha256"] == video["sha256"]
            and source["profile"] == video["soak"] == arm["profile"], "wrong raw pilot")
    log = raw.read_text()
    frames, windows = records(log, "FV_SPIKE="), records(log, "FV_UDP_VIDEO_WINDOW=")
    t, = records(log, "FV_UDP_VIDEO=")
    controls = records((folder/"fanout-spike-control.log").read_text(), "")
    rows = list(intervals(frames, controls, t))
    enrich(frames, rows)
    aligned = list(aligned_windows(rows, windows, controls))
    require(all(r["work_samples"] for r in aligned if r["seconds"] >= 1)
            and any(r["tick_report_max_ms"] is not None for r in rows), "missing host control")
    issues = validate(windows, t, delivery="channel", seconds=180) + interval_gate(rows, 180)
    require(t == video["total"] and all(i in source["issues"] for i in issues)
            and source["passed"] is (not source["issues"]) and (not arm["passed"] or source["passed"]),
            "inconsistent pilot decision")
    # A previous latency or delivery failure can prevent the optional manifest
    # receipt. Derive mode, CPU and host costs from the retained raw streams.
    retry = gather_receipt(frames, arm["arm"].startswith("B"))
    require(retry is not None and retry == source.get("gather", retry), "gather mismatch")
    peak = peak_context(rows[:-3], aligned)
    require(peak["peak_pct"] == source["overview"]["active"]["peak_pct"], "peak mismatch")
    start, stop = frames[0]["time"], frames[-4]["time"]
    work = [v for v in controls if v["kind"] == "work" and start <= v["from"] <= v["to"] <= stop]
    late = [(v["due"]-start, v["to"]-start) for v in controls
            if v["kind"] == "late_tick" and start <= v["due"] <= v["to"] <= stop]
    worst = max(late, key=lambda v: v[1]-v[0], default=None)
    g = frames[-1]["go"]
    result = dict(arm_passed=arm["passed"], source_passed=source["passed"], receipt="receipt" in arm,
                  sent=t["sent"], verified=t["received"], lost=t["lost"], mbps=t["mbit_s"],
                  cpu_pct=t["remaining_cpu_pct"], hev_pct=t["hev_cpu_pct"], **peak,
                  max_gap_ms=t["max_gap_ms"], latency_max_ms=t["latency_p100_ms"], lag_ms=t["max_lag_ms"],
                  read8_calls=g["read8_calls"], group_scalar=g["group_scalar"], guard_expired=g["guard_expired"],
                  reader_ms=[v/1e6 for v in g["reader_ns"]], buffer_bytes=g["read8_after"],
                  socket_us=median(v["socket_us"] for v in work), hash_us=median(v["hash_us"] for v in work),
                  late_ticks=len(late), worst_tick_ms=1000*(worst[1]-worst[0]) if worst else None,
                  worst_tick_end_s=worst[1] if worst else None)
    if t["lost"]:
        before, after = [udp_full((folder/f"{stem}-{k}.txt").read_text()) for k in ("before", "after")]
        path = reconcile("ipv4", t, video["path"], after-before)
        require(path == source["path"], "UDP path mismatch")
        result["loss"] = loss_context(t, path, g["read8_packets"]-frames[0]["go"]["read8_packets"], g, late)
    return result


def context(root):
    result = {}
    for path in sorted(root.glob("*/"+MANIFEST)):
        with TemporaryDirectory(dir=root.parent) as tmp:
            dest = Path(tmp)
            manifest = restore(path.parent, dest)  # checks every file digest, including host controls
            arch = (dest/"A1"/"runner.txt").read_text().splitlines()[0]
            require(arch in ("arm64", "x86_64") and arch not in result, "unexpected Mac architecture")
            arms = {a["arm"]: summarize(dest/a["arm"], a) for a in manifest["arms"]}
            deltas = {b+"-"+a: {k: arms[b][k]-arms[a][k] for k in DELTA}
                      for b, a in (("B1", "A1"), ("B2", "A2"))}
            result[arch] = dict(passed=manifest["passed"], arms=arms, descriptive_deltas=deltas)
    require(len(result) == 2, "need both Mac campaigns")
    return result


def numeric(value):
    """Only fixed keys and validated arm/architecture names may be strings."""
    if isinstance(value, dict):
        return all(map(numeric, value.values()))
    if isinstance(value, (list, tuple)):
        return all(map(numeric, value))
    return value is None or isinstance(value, (int, float))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    result = context(cli.parse_args().root)
    require(numeric(result), "unexpected text in metrics")
    print(json.dumps(result, indent=2, allow_nan=False))
