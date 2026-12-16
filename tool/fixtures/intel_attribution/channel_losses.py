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


def location(total, path, reads, g):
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
    return dict(sent=sent, dispatched=dispatched, peer_writes=written,
                queue_peak=g["queue_peak"], queue_overflow=g.get("queue_overflow"),
                queued=g["queue_queued"], popped=g["queue_popped"], outside=outside,
                spill_sent=g.get("spill_sent"), spill_seen=g.get("spill_seen"),
                hev_reads=read, hev_drops=reads["dropped"], bridge=bridge, verified=delivered,
                lost=lost, first_id=total["first_missing"], last_id=total["last_missing"],
                ranges=total["missing_ranges"], longest=total["longest_missing"],
                host_full_buffer_delta=path["udp_full_buffer_delta"],
                between_peer_and_hev=exact, drain_ms=total["drain_ms"])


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
        require(("dispatch" in case) == ("mb_packets" in g), "missing dispatcher")
        data = location(total, paths[mode], reads, g)
        with (folder/("fanout-sender-"+mode+".csv")).open() as f:
            require(f.readline().strip() == sender_trace.HEADER, "sender header")
            bursts = list(csv.reader(f))
        events = records((folder/"fanout-spike-control.log").read_text(), "")
        summary, _ = sender_trace.analyze(bursts, frames[0]["time"], total, events)
        sender_trace.policy(mode, log.splitlines(), summary)
        yield dict(run=run, arch=arch, mode=mode, **data, **bracket(total, frames, bursts))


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
