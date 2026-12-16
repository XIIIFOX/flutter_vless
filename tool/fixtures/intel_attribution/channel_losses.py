"""Audit missing UDP IDs independently of timing and CPU verdicts.

Run on the same extracted, digest-checked Mac artifacts as dispatch_windows.
The kernel buffer counter belongs to the whole runner. It is never used
to infer an individual socket drop or to fill in a missing Xray count.
"""
import argparse
import csv
import json
from pathlib import Path

from intel_history import require
import sender_trace
from udp_drain_stats import counters
from udp_path import trace
from udp_spike import records
from udp_video import PAYLOAD, batch_receipt


def location(total, path, reads, g, family="ipv4"):
    sent, lost = total["sent"], total["lost"]
    delivered = total["received"]
    require(sent - delivered == lost and 0 < lost <= sent and
            0 <= total["first_missing"] <= total["last_missing"] < sent and
            1 <= total["missing_ranges"] <= lost and
            1 <= total["longest_missing"] <= lost <= total["last_missing"]-total["first_missing"]+1,
            "invalid missing packet range")
    if total["missing_ranges"] == 1:
        require(total["last_missing"]-total["first_missing"]+1 == lost == total["longest_missing"],
                "one inconsistent range")
    # Peer, dispatcher and HEV include the setup reply. The bridge counts
    # only packets inside the transfer plus separate IP control messages.
    dispatched = g["mb_packets"]-1 if "mb_packets" in g else None
    written, read = g["peer_writes"]-1, reads["packets"]-1
    bridge = path["bridge_packets"] - total["control_packets"]
    outside = g["peer_writes"] - g["queue_heads"] - g["queue_queued"] - g.get("spill_sent", 0)
    queue_clean = (g["queue_queued"] == g["queue_popped"] and
                   g["queue_disposed"] == g["queue_stale"] == 0 and outside >= 0)
    exact = (total["bad_packets"] == total["duplicates"] == total["reordered"] == total["unsent"] == 0
             and total["drain_ms"] >= 2000 and reads["blocked"] == reads["dropped"] == 0
             and path["full_xray_volume"] and path["matched_egress"] and queue_clean
             and sent == dispatched == written and read == bridge == delivered)
    # Some losses occur before Xray sees the datagrams. Require both
    # original byte counters and the dispatch count to agree exactly.
    xray = path.get("xray", {})
    source = xray.get("outbound>>>loopback>>>traffic>>>downlink")
    relay = xray.get("inbound>>>hev>>>traffic>>>downlink")
    pre = (dispatched == written == read == bridge == delivered and path["matched_egress"]
           and source == delivered * PAYLOAD and relay == delivered * (PAYLOAD + (10 if family=="ipv4" else 22))
           and total["bad_packets"] == total["duplicates"] == total["reordered"] == total["unsent"] == 0
           and total["drain_ms"] >= 2000 and reads["blocked"] == reads["dropped"] == 0 and queue_clean)
    return dict(sent=sent, dispatched=dispatched, peer_writes=written,
                queue_peak=g["queue_peak"], queue_overflow=g.get("queue_overflow"),
                queued=g["queue_queued"], popped=g["queue_popped"], outside=outside,
                spill_sent=g.get("spill_sent"), spill_seen=g.get("spill_seen"),
                hev_reads=read, hev_drops=reads["dropped"], bridge=bridge, verified=delivered,
                lost=lost, first_id=total["first_missing"], last_id=total["last_missing"],
                ranges=total["missing_ranges"], longest=total["longest_missing"],
                host_full_buffer_delta=path["udp_full_buffer_delta"],
                between_peer_and_hev=exact, before_xray_volume=pre, drain_ms=total["drain_ms"])


def bracket(total, frames, bursts):
    """Bound the send period of all missing IDs by complete group timestamps."""
    epoch = frames[0]["time"]
    first = total["first_missing"]
    lo, hi = bursts[first//8], bursts[total["last_missing"]//8]
    start, end = float(lo[4]) - epoch, float(hi[5]) - epoch
    require(0 <= start <= end and int(lo[8]) == int(hi[8]) == 8, "missing burst timing")
    failures = [i for i,f in enumerate(frames) if f["go"]["queue_errors"]]
    before = after = None
    if failures:
        i = failures[0]
        after = frames[i]["time"] - epoch
        if i:
            before = frames[i-1]["time"] - epoch
    # Only the permanent socket fallback has this implication. A transient
    # spill may already have returned to queued operation by the first ID.
    proven = bool(failures and after < start and frames[failures[0]]["go"]["peer_writes"] <= first+1)
    return dict(fallback_after_s=before, fallback_by_s=after,
                first_group_start_s=start, last_group_end_s=end, fallback_before_loss=proven)


def burst_control(total, frames, bursts, events):
    """Compare the longest send operation with an independent timer.

    The verification gap has a different clock. Its endpoints are unknown.
    Do not substitute sender times for verifier timestamps.
    """
    epoch = frames[0]["time"]
    i, row = max(enumerate(bursts), key=lambda pair: float(pair[1][5])-float(pair[1][4]))
    start, end = float(row[4]), float(row[5])
    require(abs((end-start)*1000 - total["max_burst_ms"]) < .001, "burst duration mismatch")
    ticks = [(r["due"],r["to"]) for r in events if r["kind"] == "late_tick" and
             r["due"] < end and start < r["to"]]
    require(all(a < b for a,b in ticks) and all(a[1] <= b[0] for a,b in zip(ticks,ticks[1:])),
            "timer events overlap")
    covered = sum(min(b,end)-max(a,start) for a,b in ticks)
    left = max((x for x in frames if x["time"] <= start), key=lambda x:x["time"])
    right = min((x for x in frames if x["time"] >= end), key=lambda x:x["time"])
    gc = (right["go"]["gc_cpu_seconds"]-left["go"]["gc_cpu_seconds"])*1000
    require(gc>=0, "GC regression")
    return dict(longest_burst_index=i, burst_start_s=start-epoch, burst_end_s=end-epoch,
                burst_ms=(end-start)*1000, late_tick_overlap_ms=covered*1000,
                max_verification_gap_ms=total["max_gap_ms"], sample_start_s=left["time"]-epoch,
                sample_end_s=right["time"]-epoch, gc_cpu_ms=gc)


def extract(run, folder):
    arch = (folder/"runner.txt").read_text().splitlines()[0]
    paths = trace(folder)
    trials = json.loads((folder/"fanout-video.json").read_text())
    for case in trials:
        total, mode = case["total"], case["mode"]
        if not total["lost"]:
            continue
        require(not case["passed"], "unrecorded loss")
        log = (folder/("fanout-video-"+mode+".log")).read_text()
        frames = records(log, "FV_SPIKE=")
        reads = counters(log, True, total)
        require(reads == case["reads"] and frames[-4]["state"] == "end", "HEV counters")
        g = frames[-4]["go"]
        if "mb_packets" in g:
            try:
                dispatch = batch_receipt(frames, total, spill=mode.endswith(("-spill", "-guard")))
            except ValueError as exc:
                require("dispatch" not in case and str(exc) in case["issues"], "unrecorded dispatch issue")
            else:
                require(dispatch == case.get("dispatch"), "missing dispatcher")
        data = location(total, paths[mode], reads, g, mode.split("-")[0])
        with (folder/("fanout-sender-"+mode+".csv")).open() as f:
            require(f.readline().strip() == sender_trace.HEADER, "sender header")
            bursts = list(csv.reader(f))
        events = records((folder/"fanout-spike-control.log").read_text(), "")
        summary, _ = sender_trace.analyze(bursts, frames[0]["time"], total, events)
        sender_trace.policy(mode, log.splitlines(), summary)
        yield dict(run=run, arch=arch, mode=mode, **data, **bracket(total, frames, bursts),
                   **burst_control(total, frames, bursts, events))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("archives", nargs="+")
    args = parser.parse_args()
    output = []
    for arg in args.archives:
        run, folder = arg.split(":", 1)
        output.extend(extract(int(run), Path(folder)))
    require(output and len({(r["run"],r["arch"],r["mode"]) for r in output}) == len(output),
            "expected unique loss cases")
    with (args.out/"macos-losses.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(output[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(output)
    print(len(output), "trials with missing packets")


if __name__ == "__main__":
    main()
