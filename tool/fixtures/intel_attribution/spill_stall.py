"""Reconcile failed single-flow credit hours, using only the captured raw logs.

python3 -B tool/fixtures/intel_attribution/spill_stall.py build/dec16-udp/gh-sustained/49702817775

Output contains relative clocks only. A host-wide drop counter corroborates
a total but cannot identify a socket. Concurrent counters reconcile after drain.
"""
import argparse
from bisect import bisect_right
from hashlib import sha256
from itertools import accumulate
import json
from pathlib import Path
from statistics import median

from intel_history import require
from udp_drain_stats import counters
from udp_path import reconcile, udp_full
from udp_soak import enrich, interval_gate
from udp_spike import aligned_windows, intervals, records
from udp_video import PAYLOAD, PPS, buffer_path


def balance(total, path, reads, g):
    """The pre-transfer proof is in read8 and HEV turns. The later 68-byte
    control is in the HEV egress totals. Neither belongs in the video bytes."""
    sent, received = total["sent"], total["received"]
    keys = ("read8_packets", "mb_packets", "peer_writes", "queue_heads", "queue_queued",
            "queue_popped", "queue_errors", "queue_overflow", "spill_started", "spill_sent",
            "spill_seen", "spill_resumed", "spill_pending", "guard_waits", "guard_resumed",
            "guard_expired", "guard_cancelled")
    require(all(type(g[k]) is int and g[k] >= 0 for k in keys), "invalid counter")
    rx, rem = divmod(path["xray"]["outbound>>>loopback>>>traffic>>>downlink"], PAYLOAD)
    relay, extra = divmod(path["xray"]["inbound>>>hev>>>traffic>>>downlink"], PAYLOAD + 10)
    read = reads["packets"] - 1
    pending = g["spill_sent"] - g["spill_seen"]
    require(0 <= received <= read <= rx <= sent and sent - received == total["lost"]
            and not rem and not extra and rx == relay and path["matched_egress"]
            and not (total["bad_packets"] or total["duplicates"] or total["reordered"]), "volume mismatch")
    require(rx + 1 == g["read8_packets"] == g["mb_packets"] == g["peer_writes"]
            == g["queue_heads"] + g["queue_queued"] + g["spill_sent"]
            and g["queue_popped"] == g["queue_queued"] and not g["queue_errors"]
            and g["spill_started"] == g["queue_overflow"] == g["spill_resumed"] + int(pending > 0)
            and g["guard_waits"] == g["guard_resumed"] + g["guard_expired"] + g["guard_cancelled"]
            and rx - read == pending == g["spill_pending"]
            and 0 <= read - received == reads["dropped"] <= reads["blocked"], "unbalanced spill or HEV")
    host = path["udp_full_buffer_delta"]
    return dict(sent=sent, xray_read=rx, xray_relay=relay, hev_read=read, received=received,
                before_xray=sent-rx, spill_pending=pending, hev_blocked=reads["blocked"],
                hev_dropped=read-received, lost=sent-received, host_full_delta=host,
                host_equals_pre_hev_loss=host == sent-read)


def stall(rows):
    """A positive pending gauge alone can just mean in-flight packets.
    Require the final episode to persist through all idle snapshots."""
    pending = episodes = 0
    start = None
    for i, r in enumerate(rows):
        for key in ("spill_started", "spill_resumed", "spill_sent", "spill_seen", "guard_expired"):
            require(type(r[key]) is int and r[key] >= 0, "counter reset")
        pending += r["spill_sent"] - r["spill_seen"]
        episodes += r["spill_started"] - r["spill_resumed"]
        require(pending == r["spill_pending"] >= 0 and episodes == int(pending > 0), "bad spill transition")
        if r["spill_started"]:
            start = i
    if not pending:
        return None
    require(start is not None, "missing final episode")
    tail = rows[start+1:]
    require(tail and all(not (r["queue_heads"] or r["queue_queued"] or r["spill_resumed"])
                         and r["spill_pending"] for r in tail), "fast path still active")
    expired = [r for r in rows[start:] if r["guard_expired"]]
    return dict(episode_interval_s=[rows[start]["start_s"], rows[start]["end_s"]],
                last_expiry_s=expired[-1]["end_s"] if expired else None,
                remaining_spill_sent=sum(r["spill_sent"] for r in tail),
                remaining_read8=sum(r["read8_packets"] for r in tail),
                final_pending=pending)


def context(group, controls):
    lo, hi = group[0]["uptime_s"] - group[0]["dt"], group[-1]["uptime_s"]
    span = hi-lo
    work = [v for v in controls if v["kind"] == "work" and lo <= v["from"] <= v["to"] <= hi]
    late = [min(hi, v["to"])-max(lo, v["due"]) for v in controls
            if v["kind"] == "late_tick" and lo < v["to"] and v["due"] < hi]
    def mean(k):
        return sum(r[k]*r["dt"] for r in group)/span
    return dict(start_s=group[0]["start_s"], end_s=group[-1]["end_s"], cpu_pct=mean("cpu_pct"),
                hev_pct=mean("hev_pct"), gc_cpu_pct=sum(r["gc_ms"] for r in group)/(10*span),
                cycles=sum(r["cycles"] for r in group), ge50=sum(r["cpu_pct"] >= 50 for r in group),
                mbps=sum(r["received"] for r in group)*PAYLOAD*8/1e6/span,
                spill_sent=sum(r["spill_sent"] for r in group), work_samples=len(work),
                socket_us=median(v["socket_us"] for v in work) if work else None,
                hash_us=median(v["hash_us"] for v in work) if work else None,
                worst_tick_overlap_ms=max(late, default=0)*1000)


def timer_context(frames, controls):
    tick = max((c for c in controls if c["kind"] == "late_tick"
                and frames[0]["time"] < c["to"] <= frames[-4]["time"]),
               key=lambda c: c["to"]-c["due"])
    # Non-atomic samples include in-flight datagrams. Compare plateaus, never
    # ascribe a particular missing sequence number to a wall-clock tick.
    def deficit(lo, hi):
        samples = [f["sent"] + 1 - f["go"]["read8_packets"] for f in frames
                   if lo <= f["time"] - tick["to"] <= hi]
        return median(samples) if samples else None
    return dict(end_s=tick["to"]-frames[0]["time"], lateness_ms=(tick["to"]-tick["due"])*1000,
                median_sent_minus_read8_before=deficit(-30, -10),
                median_sent_minus_read8_after=deficit(10, 30))


def gap_candidates(total):
    """Bracket possible one-second verification gaps using the shared 100 ms clock.

    Two occupied edge bins can contribute less than 200 ms. At least
    nine whole empty bins must lie between them. Counts are group send
    completions and payload verifications, not reads at the tunnel boundary.
    """
    sent, verified = total["sent_by_100ms"], total["received_by_100ms"]
    require(len(sent) == len(verified) > 0
            and all(type(n) is int and n >= 0 for bins in (sent, verified) for n in bins)
            and sum(sent) == total["sent"] and sum(verified) == total["received"],
            "inconsistent transfer bins")
    previous = None
    result = []
    for i, count in enumerate(verified):
        if not count:
            continue
        if previous is not None and i - previous >= 10:
            start = previous + 1
            result.append(dict(start_s=start/10, end_s=i/10,
                               send_completions=sum(sent[start:i]),
                               sending_bins=sum(n > 0 for n in sent[start:i]),
                               verified_next_bin=count))
        previous = i
    return result


def fifo_windows(rows, windows, controls):
    """Keep wait, clock and verification events even on an otherwise clean path."""
    events = []
    start = 0
    for w in windows:
        end = w["elapsed_s"]
        span = [r for r in rows if start < r["end_s"] <= end]
        require(span and abs(span[-1]["end_s"] - end) < 1e-6, "missing window boundary")
        start = end
        totals = {k: sum(row[k] for row in span) for k in
                  ("sent", "received", "read8_packets", "guard_waits", "guard_ns",
                   "spill_sent", "spill_seen", "gc_ms")}
        if (totals["guard_waits"] or totals["guard_ns"] or w["max_gap_ms"] >= 1000 or
                w["max_send_gap_ms"] >= 1000 or abs(totals["sent"]-totals["read8_packets"]) >= 256):
            events.append(dict(window=w["window"], max_gap_ms=w["max_gap_ms"],
                               max_send_gap_ms=w["max_send_gap_ms"], **totals,
                               pending=span[-1]["spill_pending"], context=context(span, controls)))
    return events


def summarize(folder, *, fifo=False):
    source = json.loads((folder/"fanout-soak.json").read_bytes())
    video, = json.loads((folder/"fanout-video.json").read_bytes())
    stem = "fanout-video-ipv4-guard"
    raw = (folder/(stem+".log")).read_bytes()
    require(sha256(raw).hexdigest() == source["log_sha256"] == video["sha256"]
            and source["profile"] == video["soak"] and video["group_comparison"] == "spill-credit-single",
            "unexpected credit hour")
    if fifo:
        require(source["profile"] in ("credit-hour-fifo-ipv4", "credit-hour-fifo-reserve-ipv4")
                and source["passed"] is (not source["issues"]), "unexpected FIFO hour")
    else:
        require(source["profile"] == "credit-hour-ipv4" and source["passed"] is False
                and video["passed"] is False and source["issues"], "expected original failed credit hour")
    log = raw.decode()
    frames, windows = records(log, "FV_SPIKE="), records(log, "FV_UDP_VIDEO_WINDOW=")
    t, = records(log, "FV_UDP_VIDEO=")
    seconds = t["planned_seconds"]
    tx = list(accumulate(t["sent_by_100ms"]))
    require(t == video["total"] and seconds == 3600 and tx[-1] == t["sent"] == seconds*PPS
            and all(type(n) is int and n >= 0 for n in t["sent_by_100ms"])
            and ((fifo and t["lost"] == 0) or 0 <= t["first_missing"] <= t["last_missing"] < tx[-1]),
            "invalid send bins")
    reads = counters(log, True, t)
    before, after = [udp_full((folder/f"{stem}-{stage}.txt").read_text()) for stage in ("before", "after")]
    path = reconcile("ipv4", t, buffer_path(log, 0, verify_capacity=False), after-before)
    require(path == source["path"] and reads == video["reads"], "incorrect path receipt")
    final = frames[-1]["go"]
    counts = balance(t, path, reads, final)
    controls = records((folder/"fanout-spike-control.log").read_text(), "")
    # Use the original clock/volume and CPU checks. Join independent work and
    # late-tick intervals only where reported, without a quadratic rescan.
    rows = list(intervals(frames, [controls[0], controls[-1]], t))
    pauses = enrich(frames, rows)
    aligned = list(aligned_windows(rows, windows, []))
    require(all(i in source["issues"] for i in interval_gate(rows, seconds, fifo=fifo)), "clock receipt mismatch")
    freeze = stall(rows)
    require(counts["spill_pending"] == (freeze or {}).get("final_pending", 0), "pending mismatch")
    active = [r for r in rows if r["state"] != "idle"]
    peak = max(active, key=lambda x: x["cpu_pct"])
    gap = max(aligned, key=lambda x: x["max_gap_ms"])
    def window_context(w):
        return context([r for r in active if w["end_s"]-w["seconds"]+1e-6 < r["end_s"] <= w["end_s"]], controls)
    if freeze:
        start, end = freeze["episode_interval_s"]
        # Exclude the transition, injected reader pauses and end-of-run drain.
        freeze["before"] = context([r for r in active if 60 <= r["start_s"] and r["end_s"] <= start-5], controls)
        freeze["after"] = context([r for r in active if end+5 < r["start_s"] and r["end_s"] <= seconds], controls)
    if fifo:
        require(final["fifo_enabled"] is True and not any(final[k] for k in
                ("fifo_used", "fifo_disposed", "fifo_rejected")), "incomplete FIFO accounting")
        return dict(profile=source["profile"], log_sha256=source["log_sha256"],
                    passed=source["passed"], counts=counts, freeze=freeze,
                    events=fifo_windows(active, windows, controls),
                    possible_second_gaps=gap_candidates(t), peak=context([peak], controls),
                    guard_waits=final["guard_waits"], guard_max_ms=final["guard_max_ns"]/1e6,
                    worst_tick=timer_context(frames, controls))
    return dict(passed=False, clock_failed="incomplete one-second clock" in source["issues"],
                counts=counts, missing_ranges=t["missing_ranges"], longest_missing=t["longest_missing"],
                first_missing_send_bin_s=bisect_right(tx, t["first_missing"])/10,
                last_missing_send_bin_s=bisect_right(tx, t["last_missing"])/10,
                reader_completion_s=[rows[i]["end_s"] for i in pauses],
                guard_expired=final["guard_expired"], guard_max_ms=final["guard_max_ns"]/1e6,
                freeze=freeze, all_active=context(active, controls), peak=context([peak], controls),
                max_gap_ms=gap["max_gap_ms"], gap_window=window_context(gap),
                possible_second_gaps=gap_candidates(t),
                peak_5s_pct=max(r["cpu_pct"] for r in aligned),
                ge50_5s=sum(r["cpu_pct"] >= 50 for r in aligned),
                worst_tick=timer_context(frames, controls), gc_limiter=active[-1]["gc_limiter"])


def report(root, *, fifo=False):
    result = {}
    for folder in root.glob("default-release-macos-*"):
        if folder.is_dir():
            arch = (folder/"runner.txt").read_text().splitlines()[0]
            require(arch in ("x86_64", "arm64") and arch not in result, "unexpected runner")
            result[arch] = summarize(folder, fifo=fifo)
    require(result and (fifo or len(result) == 2), "missing Mac runners")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("campaign", type=Path)
    cli.add_argument("--fifo", action="store_true", help="Inspect archived IPv4 FIFO hours by architecture")
    args = cli.parse_args()
    print(json.dumps(report(args.campaign, fifo=args.fifo), indent=2, sort_keys=True, allow_nan=False))
