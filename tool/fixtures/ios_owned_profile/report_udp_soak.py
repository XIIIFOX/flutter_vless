"""Verify one or more journaled physical-device trials without exporting device identifiers."""
import argparse
import csv
import json
import math
from pathlib import Path

from provider_windows import crosscheck
from report_udp_cpu import MIB, GROUP_COUNTS, _report, series, require, write

CORE = ("seq", "kind", "pid", "generation")
STAMP = CORE + ("uptime_ns",)
COUNTERS = ("gc_cycles", "gc_cpu_seconds", "heap_allocated_total_bytes", "gc_mark_assist_cpu_seconds",
            "peer_writes", "queue_popped", "queue_queued", "queue_heads", "queue_errors",
            "queue_stale", "queue_disposed", "gc_limiter_last_enabled_cycle")
POLICY = ("gomaxprocs", "gogc", "memory_limit_bytes")


def numbers(path):
    with path.open() as f:
        return [{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)]


def cpu_below_limit(samples, fields, start, end):
    """Check whole observed intervals, including both edges, without rounding."""
    for a,b in zip(samples,samples[1:]):
        if b["uptime_ns"]/1e9 <= start or a["uptime_ns"]/1e9 >= end:
            continue
        used_us = sum(b[k]-a[k] for k in fields)
        if not 0 <= used_us*2000 < b["uptime_ns"]-a["uptime_ns"]:
            return False
    return True


def provider_agrees(clocks, provider):
    """Build 161 polls RUSAGE_SELF twice on the same serial watchdog queue."""
    periodic = [c for c in clocks if c["kind"]==0]
    # Kind 1 and 2 are IPC anchors without a paired poll. The watchdog may
    # also run before recording starts or after the final anchor.
    polls = [p for p in provider if periodic[0]["uptime_ns"] <= p["uptime_ns"] <=
             periodic[-1]["uptime_ns"] + 10_000_000]
    if len(polls) != len(periodic):
        return False
    for c,p in zip(periodic,polls):
        skew_ns = p["uptime_ns"] - c["uptime_ns"]
        extra_us = p["cpu_us"] - c["user_us"] - c["system_us"]
        # The journal timestamp precedes thread sampling. Its process CPU
        # read comes immediately before the provider poll. Give every thread
        # the full observed skew plus 2 us for integer user/system clocks.
        if not (0 <= skew_ns <= 10_000_000 and p["ready"]==p["hev_running"]==1
                and c["threads"] > 0 and 0 <= extra_us*1000 <= c["threads"]*(skew_ns+2000)):
            return False
    return True


def integrity(r, clocks, snapshots):
    seconds = r["sampleSeconds"]
    require(type(seconds) is int and seconds in (180,3600) and r["sampleFilesOK"] is True,
            "incomplete sampling files")
    first, last = r["goBefore"], r["goAfter"]
    require(first["cpuRows"]==first["goRows"]==1 and r["rate"]==4096,
            "unexpected start or rate")
    require(3 <= len(clocks) == last["cpuRows"] <= seconds//5+32 and
            len(snapshots) == last["goRows"] == 2+(len(clocks)-2)//12, "invalid sample count")
    for anchor, tick, snap in ((first,clocks[0],snapshots[0]),(last,clocks[-1],snapshots[-1])):
        require(anchor["sampleOK"] is True and anchor["sampleSeconds"] == seconds and
                len(anchor["cpu"]) == 1 and
                {k:v for k,v in tick.items() if k not in CORE+("ready","hev_running")}==anchor["cpu"][0]
                and anchor["metrics"] == snap["metrics"] and all(anchor[k]==snap[k] for k in STAMP),
                "inconsistent anchor")
    for i,c in enumerate(clocks,1):
        expected = 1 if i==1 else 2 if i==len(clocks) else 0
        require(c["seq"]==i and c["kind"]==expected and c["pid"]==first["pid"] and
                c["generation"]==first["generation"] and c["ready"]==c["hev_running"]==1 and
                min(c.values())>=0, "missing or unready CPU sample")
    previous = first["metrics"]
    for i,s in enumerate(snapshots):
        pair = clocks[-1] if i==len(snapshots)-1 else clocks[i*12]
        require(all(s[k]==pair[k] for k in CORE) and
                0 <= s["uptime_ns"]-pair["uptime_ns"] <= 1_000_000_000, "unpaired Go sample")
        m = s["metrics"]
        require(set(m)==set(previous) and all(type(v) in (float,int,bool) and math.isfinite(v)
                                              and v>=0 for v in m.values()) and
                all(m[k]==previous[k] for k in POLICY) and
                all(m[k]>=previous[k] for k in COUNTERS) and
                all(m[k]>=previous[k] for k in GROUP_COUNTS if k in m), "Go settings or counters changed")
        previous = m
    start, end = r["transferStartedAt"], r["transferEndedAt"]
    require(clocks[0]["uptime_ns"]/1e9 <= start < r["lastBodyAt"] <= end <= clocks[-1]["uptime_ns"]/1e9
            and abs(r["seconds"] - (end-start)) < 1e-5 and
            0 < r["senderSeconds"] <= r["seconds"] + 1e-5 and
            abs(r["seconds"]-max(r["senderSeconds"],r["lastBodyAt"]-start))<1e-5 and
            abs(r["offeredMbps"]-r["sent"]*r["payloadSize"]*8/r["senderSeconds"]/1e6)<1e-5 and
            abs(r["mbps"]-r["verifiedBytes"]*8/(end-start)/1e6)<1e-5,
            "journal does not cover the transfer")


def minutes(trial, r):
    """Keep contiguous 100 ms bins. A late tail is separate, never folded into minute 60."""
    send, recv = r["sentBy100ms"], r["receivedBy100ms"]
    require(len(send)==len(recv)==(r["sampleSeconds"]+10)*10, "missing bins")
    for data, duration, gap in ((recv,r["lastBodyAt"]-r["transferStartedAt"],r["maxGapMs"]),
                               (send,r["senderSeconds"],r["maxSendGapMs"])):
        occupied = [i for i,n in enumerate(data) if n]
        require(occupied and occupied[-1]<=duration*10+1e-4, "packet after transfer")
        # A run of whole empty bins is a lower bound. Send bins are tagged
        # after a complete burst, while the sender gap uses its wake time.
        empty = max([occupied[0]]+[b-a-1 for a,b in zip(occupied,occupied[1:])])
        require(empty<10 or gap>=1000, "missing gap in receipt")
    for i in range(0,len(send),600):
        tx,rx = sum(send[i:i+600]),sum(recv[i:i+600])
        tail = i>=r["sampleSeconds"]*10
        if not tail or tx or rx:
            yield dict(trial=trial,minute=i//600+1,tail=tail,sent=tx,received=rx,
                       mbit_s=None if tail else rx*1280*8/60000000)


def fixed_windows(trial, r):
    """Keep contiguous packet time apart from irregular CPU poll boundaries."""
    send, recv = r["sentBy100ms"], r["receivedBy100ms"]
    require(len(send)==len(recv)==(r["sampleSeconds"]+10)*10 and
            all(type(n) is int and n>=0 for data in (send,recv) for n in data) and
            sum(send)==r["sent"] and sum(recv)==r["received"],"invalid packet timeline")
    delta = 0
    for i in range(0,len(send),50):
        tx,rx = send[i:i+50],recv[i:i+50]
        tail = i >= r["sampleSeconds"]*10
        if tail and not (sum(tx) or sum(rx)):
            continue
        # A burst receives its send timestamp after the last send. Either
        # sign is possible here. This is not a socket queue length.
        history = []
        for a,b in zip(tx,rx):
            delta += a-b
            history.append(delta)
        yield dict(trial=trial,start_s=i//10,end_s=i//10+5,tail=tail,
                   sent=sum(tx),received=sum(rx),sent_minus_received=delta,
                   min_difference=min(history),max_difference=max(history),
                   min_rx_100ms=min(rx),max_rx_100ms=max(rx),
                   mbit_s=None if tail else sum(rx)*1280*8/5000000)


def analyze(path):
    r = json.loads((path/"receipt.json").read_bytes())
    ticks = numbers(path/"cpu.csv")
    snapshots = [json.loads(x) for x in (path/"go.jsonl").read_text().splitlines()]
    integrity(r,ticks,snapshots)
    target = r["sampleSeconds"]
    trial = path.name
    start, end = r["transferStartedAt"], r["transferEndedAt"]
    result, windows, flows = _report(path, journal=ticks)
    provider = numbers(path/"provider.csv")
    pairs = crosscheck(trial, ticks, provider, start, r["lastBodyAt"], windows)
    bins = list(minutes(trial,r))
    # The untrimmed first and last interval may include setup or drain.
    # Do not assign their CPU to a fabricated partial transfer.
    whole = series(ticks,start,end,channels=True,keep_incomplete=True,anchored=True)
    brackets = [dict(trial=trial,window=i+1,overlaps=w["end_s"]>0 and w["start_s"]<end-start,
                     **w) for i,w in enumerate(whole)]
    active = [w for w in brackets if w["overlaps"]]
    incomplete = sum(bool(w["missed_at_edges"] or w["left"] or w["go_sys"] is None or
                          w["hev_sys"] is None) for w in active)
    paired_ok = all(w["ready"] and w["hev_running"] and 0<=w["provider_cpu_pct"]<50
                    and w["down_bytes"]==1312*w["down_packets"] and w["down_packets"]>0
                    and w["up_bytes"]==w["up_packets"]==0 for w in pairs) and all(
                        p["footprint_bytes"]>0 for p in provider)
    # Keep exported pairs and provider_peak_pct limited to the same full
    # windows. Independently veto a hot provider edge, even if a setup poll
    # was not ready yet, and require consistent cumulative process clocks.
    clock_agreement = provider_agrees(ticks,provider)
    provider_budget = cpu_below_limit(provider, ("cpu_us",), start, end)
    process_budget = cpu_below_limit(ticks, ("user_us","system_us"), start, end)
    paired_ok = paired_ok and clock_agreement and provider_budget
    # Role clocks are read first, followed by process CPU and the paired
    # provider poll. The latter bounds start-edge skew for stable threads.
    # Allow two microseconds per thread for user/system integer truncation.
    for w,p in zip(windows,pairs):
        if w["other"] is None or w["added"] or w["left"] or w["missed_at_edges"]:
            continue
        allowance = (w["go_threads"]+1)*(max(0,p["shift_start_ms"])*1000+2)
        if -w["other"]*w["dt"]*10000>allowance:
            paired_ok = False
    active_pairs_ok = all(s["metrics"]["queue_active"]==r["udpFlows"] for s in snapshots
                          if s["kind"]==0 and start < s["uptime_ns"]/1e9 < end)
    peak = max(w["cpu"] for w in active)
    result.update(target_s=target, paired_ok=paired_ok, active_pairs_ok=active_pairs_ok, bracket_peak_pct=peak,
                  bracket_partial=incomplete, sample_rows=len(ticks), runtime_rows=len(snapshots),
                  provider_peak_pct=max(w["provider_cpu_pct"] for w in pairs),
                  min_window_mbps=min(w["received_mbps"] for w in windows),
                  below_41_93=sum(w["received_mbps"]<41.93 for w in windows),
                  provider_clock_ok=clock_agreement, provider_cpu_ok=provider_budget,
                  process_cpu_ok=process_budget)
    result["passed"] = (result["passed"] and paired_ok and active_pairs_ok and not incomplete and peak<50
                        and process_budget
                        and r["maxSendGapMs"]<1000 and r["offeredMbps"]>=41.93
                        and r["sent"]==r["planned"] and abs(r["seconds"]-target)<1)
    runtime = []
    for s in snapshots:
        m = s["metrics"]
        runtime.append(dict(trial=trial,seq=s["seq"],kind=s["kind"],elapsed_s=s["uptime_ns"]/1e9-start,
                            live_mib=m["heap_live_bytes"]/MIB,go_mib=m["runtime_memory_bytes"]/MIB,
                            goal_mib=m["heap_goal_bytes"]/MIB,goroutines=m["goroutines"],
                            udp_pairs=m["queue_active"],queue_peak=m["queue_peak"],
                            **{k:m.get(k) for k in COUNTERS+GROUP_COUNTS}))
    return [result],windows,flows,pairs,brackets,runtime,bins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    parser.add_argument("trials",nargs="+",type=Path)
    parser.add_argument("--require-hour",action="store_true")
    args = parser.parse_args()
    require(len({t.name for t in args.trials})==len(args.trials),"duplicate trial")
    args.out.mkdir(exist_ok=True,parents=True)
    groups = list(zip(*(analyze(t) for t in args.trials)))
    fixed = [row for trial in args.trials for row in
             fixed_windows(trial.name,json.loads((trial/"receipt.json").read_bytes()))]
    write(args.out/"iphone-fixed.csv",fixed)
    for suffix,data in zip(("udp","windows","flows","provider","brackets","go","minutes"),groups):
        write(args.out/f"iphone-{suffix}.csv",[r for group in data for r in group])
    if not all(r["passed"] for group in groups[0] for r in group):
        raise SystemExit("Failed device trial retained.")
    if args.require_hour and not any(r["target_s"]==3600 for group in groups[0] for r in group):
        raise SystemExit("No complete hour.")


if __name__=="__main__":
    main()
