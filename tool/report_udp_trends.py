"""Replay ten-minute blocks from audited hour tables. Keep failed runs and flags."""
import argparse
from collections import defaultdict
from pathlib import Path
from statistics import median

from report_udp_trials import read, render, require


def key(row):
    return row["platform"], row["trial"], row["mode"]


def block_summary(trial, minutes, memory, go):
    """CPU distribution of minute means. Do not mix RSS, footprint and Go heap."""
    host, name, mode = key(trial)
    phone = host.startswith("iPhone")
    start = int(minutes[0]["start_s"])
    require(len(minutes) == 10 and start % 600 == 0 and all(
        key(m) == key(trial) and int(m["start_s"]) == start + i*60
        and int(m["end_s"]) == start + (i+1)*60 and m["flags"] == trial["flags"]
        for i,m in enumerate(minutes)), "inconsistent block")

    def stat(field, fn=median):
        data = [float(m[field]) for m in minutes if m[field] != ""]
        require(len(data) in (0,10), f"partial {field} coverage")
        return fn(data) if data else None

    if phone:
        require(memory and min(memory)>0, "missing provider footprint")
    if host.startswith("macOS") or phone:
        require(go and min(go)>0, "missing Go heap")
    alloc = stat("go_alloc_bytes")
    counts = [int(m["go_gc_count"]) for m in minutes if m["go_gc_count"]]
    require(len(counts) in (0,10) and counts == sorted(counts), "GC coverage")
    return dict(platform=host,trial=name,mode=mode,flags=trial["flags"],start_s=start,end_s=start+600,
                verified=sum(int(m["verified"]) for m in minutes), min_minute_mbit_s=stat("mbit_s",min),
                minutes_below_41_93=sum(float(m["mbit_s"])<41.93 for m in minutes),
                tcp_windows=stat("tcp_windows",sum), worker_gap_windows=stat("worker_gap_windows",sum),
                median_minute_cpu_pct=stat("cpu_pct"),peak_cpu_pct=stat("cpu_peak_pct",max),
                median_minute_etw_pct=stat("etw_pct"),peak_etw_pct=stat("etw_peak_pct",max),
                median_minute_rss_mib=stat("rss_mib"),peak_rss_mib=stat("peak_rss_mib",max),
                median_minute_private_mib=stat("private_mib"),
                median_footprint_mib=median(memory) if memory else None,
                peak_footprint_mib=max(memory) if memory else None,
                median_go_alloc_mib=alloc/2**20 if alloc is not None else None,
                median_go_live_mib=median(go) if go else None,
                gc_first=counts[0] if counts else None,gc_last=counts[-1] if counts else None)


def trends(folder):
    minutes, live, footprint = defaultdict(list), defaultdict(list), defaultdict(list)
    for m in read(folder, "udp-minutes"):
        minutes[key(m)].append(m)
    for m in read(folder/"phone-soak","iphone-provider"):
        t = float(m["end_s"]) + float(m["shift_end_ms"])/1000
        footprint[m["trial"],int(t//600)].append(float(m["footprint_mib"]))
    for g in read(folder/"phone-soak", "iphone-go"):
        if g["kind"] == "0":
            # Use the same nominal 60-second polling boundaries as the minute log.
            i = round(float(g["elapsed_s"])/60)-1
            live["iPhone 13 Pro Max",g["trial"],i//10].append(float(g["live_mib"]))
    for s in read(folder, "macos-soak-intervals"):
        if s["step_s"] == "1":
            live["macOS "+s["arch"],s["run"],(int(s["window"])-1)//600].append(int(s["go_live"])/2**20)
    for trial in read(folder,"udp-trials"):
        if int(trial["target_s"]) != 3600:
            continue
        host, name, _ = key(trial)
        rows = minutes.pop(key(trial))
        require(len(rows) == 60 and int(rows[0]["start_s"]) == 0 and int(rows[-1]["end_s"]) == 3600
                and all(a["end_s"] == b["start_s"] for a,b in zip(rows,rows[1:])), "partial hour")
        for i in range(6):
            yield block_summary(trial, rows[10*i:10*i+10],
                                footprint[name,i] if host.startswith("iPhone") else [],
                                live[host,name,i])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    out = args.folder/"udp-trends.csv"
    rows = list(trends(args.folder))
    data = render(rows).encode()
    if args.check:
        require(out.read_bytes() == data, "stale trend table")
    else:
        out.write_bytes(data)
    print(len(rows), "ten-minute blocks")
