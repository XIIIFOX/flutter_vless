"""Join sanitized per-platform UDP tables. This is a measurement index, not release approval."""
import argparse
from collections import defaultdict
import csv
import io
import math
from pathlib import Path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(folder, name):
    with (folder / (name + ".csv")).open(newline="") as stream:
        return list(csv.DictReader(stream))


def paired(folder, trials, intervals, keys):
    """Match by identity. Job, architecture and variant all matter for the hosted Macs."""
    def identity(row):
        return tuple(row[k] for k in keys)

    groups = defaultdict(list)
    for w in read(folder, intervals):
        groups[identity(w)].append(w)
    data = read(folder, trials)
    require(data, "empty " + trials)
    for r in data:
        key = identity(r)
        require(key in groups, f"missing intervals or duplicate trial {key}")
        yield r, groups.pop(key)
    require(not groups, "unmatched intervals in " + intervals)


def row(platform, trial, mode, r, seconds, *, verified, missing, bad, speed, gap,
        mean, peak, memory, windows, rates, scheduler_peak=None, short_peak=None, tcp=None, worker_gaps=None):
    """All source failures survive, including invalid clocks and per-path checks."""
    sent, unsent = int(r["sent"]), int(r["unsent"])
    verified, missing, bad = map(int, (verified, missing, bad))
    duplicate, reorder = int(r["duplicates"]), int(r["reordered"])
    require(min(sent, unsent, verified, missing, bad, duplicate, reorder) >= 0
            and sent == verified + missing and sent + unsent == seconds * 4096,
            "inconsistent packet accounting for " + trial)
    speed, gap, mean, peak, memory = map(float, (speed, gap, mean, peak, memory))
    require(r["passed"] in ("True", "False"), "invalid source decision")
    require(windows and rates and memory > 0 and
            all(0 <= v < math.inf for v in [speed, gap, mean, peak, memory, *windows, *rates]
                + [p for p in (scheduler_peak, short_peak) if p is not None]), "invalid samples for " + trial)
    require(max(windows) <= peak + 1e-5, "underreported peak for " + trial)
    reasons = []
    if r["passed"] != "True":
        reasons.append("source")
    if worker_gaps:
        reasons.append("worker_coverage")
    if any((unsent, missing, bad, duplicate, reorder)):
        reasons.append("delivery")
    if speed < 41.93:
        reasons.append("speed")
    if gap >= 1000:
        reasons.append("stall")
    if max(mean, peak, scheduler_peak or 0, short_peak or 0) >= 50:
        reasons.append("cpu")
    if tcp is not None and tcp != "200/200/200":
        reasons.append("tcp")
    if seconds < 3600:
        reasons.append("short")
    return dict(platform=platform, trial=trial, mode=mode, target_s=seconds,
                source_passed=r["passed"], flags=" ".join(reasons), tcp_waves=tcp, worker_gap_windows=worker_gaps,
                cpu_mean_pct=mean, cpu_peak_pct=peak, cpu_1s_peak_pct=short_peak,
                cpu_full_peak_pct=max(windows), cpu_full_windows=len(windows),
                cpu_full_ge50=sum(v >= 50 for v in windows), etw_peak_pct=scheduler_peak,
                peak_mib=memory, mbit_s=speed, min_full_mbit_s=min(rates),
                full_below_41_93=sum(v < 41.93 for v in rates),
                max_gap_ms=gap, sent=sent, verified=verified, missing=missing, unsent=unsent,
                bad=bad, duplicates=duplicate, reordered=reorder)


def mac_mode(r):
    # Keep deliberately reduced queue limits distinct in the combined
    # table. Otherwise the diagnostics look like the ordinary 256-slot arm.
    pressure = r.get("group_comparison") == "spill-pressure"
    require(pressure == (r.get("pressure64_enabled") == "True"), "Mac pressure mismatch")
    return r["mode"] + ("/pressure64" if pressure else "")


def collect(folder, phone):
    for r, samples in paired(phone, "iphone-udp", "iphone-windows", ["trial"]):
        require(len(samples) == int(r["windows"]), "missing phone sample")
        yield row("iPhone 13 Pro Max", r["trial"], "/".join((r["arm"], r["hev_build"], r["port"])),
                  r, 60, verified=r["received"], missing=r["lost"], bad=r["badPackets"], speed=r["mbps"],
                  gap=max(float(r["maxGapMs"]), float(r.get("max_flow_gap_ms", 0))),
                  mean=r["cpu"], peak=r["cpu_peak"], memory=r["peak_mib"], worker_gaps=int(r["partial_attribution"]),
                  windows=[float(w["cpu"]) for w in samples], rates=[float(w["received_mbps"]) for w in samples])

    for kind in ("android-udp", "android-udp-pressure"):
        for r, samples in paired(folder, kind+"-trials", kind+"-windows", ["trial"]):
            s = int(r["seconds"])
            one = [w for w in samples if w["step_s"] == "1"]
            full = [w for w in samples if w["step_s"] == "5"]
            for period, group in ((1, one), (5, full)):
                require([int(w["end_s"]) for w in group] == list(range(period, s+1, period)),
                        "incomplete Android series")
            require(len(one) + len(full) == len(samples) and
                    sum(int(w["verified"]) for w in full) + int(r["after_last_sample"]) == int(r["verified"]),
                    "Android interval delivery")
            p1, p5 = float(r["peak_1s_pct"]), float(r["peak_5s_pct"])
            require(abs(max(float(w["cpu_pct"]) for w in one) - p1) < 1e-5, "Android peak")
            mode = "reader-delay" if int(r.get("induced_pause_us") or 0) > 0 else r.get("pressure", "standard")
            yield row("Android emulator", r["trial"], r["arm"] + "/" + mode,
                      r, s, verified=r["verified"], missing=r["missing"], bad=r["bad"], speed=r["received_mbps"],
                      gap=r["max_gap_ms"], mean=r["mean_pct"], peak=max(p1,p5), short_peak=p1,
                      memory=r["peak_rss_mib"], windows=[float(w["cpu_pct"]) for w in full],
                      rates=[int(w["verified"]) * 1280 * 8 * 1000 / int(w["elapsed_ns"]) for w in full])

    waves = defaultdict(list)
    for w in read(folder, "windows-waves"):
        waves[w["run"]].append(w)
    for r, samples in paired(folder, "windows-sustained", "windows-intervals", ["run", "runner", "worker", "ip"]):
        s = int(r["duration_s"])
        tcp = waves.pop(r["run"], [])
        require(len(samples)*5 == s and [w["wave"] for w in tcp] == ["1","2","3"], "Windows coverage")
        yield row(r["runner"], r["run"], r["ip"]+"/"+r["worker"], r, s, verified=r["verified"],
                  missing=r["missing"], bad=r["bad"], speed=r["received_mbps"], gap=r["max_verification_gap_ms"],
                  mean=r["mean_cpu_pct"], peak=r["peak_cpu_pct"], memory=r["peak_rss_mib"],
                  windows=[float(w["process_cpu_pct"]) for w in samples], rates=[float(w["mbps"]) for w in samples],
                  scheduler_peak=float(r["etw_peak"]) if r["etw_valid"] == "True" else None,
                  worker_gaps=sum(w["xray_zero_ticks"] == "True" or w["tun2socks_zero_ticks"] == "True"
                                  for w in samples),
                  tcp="/".join(w["error"] or w["connections"] for w in tcp))
    require(not waves, "unmatched TCP waves")

    for r, samples in paired(folder, "macos-trials", "macos-intervals", ["run", "arch", "mode"]):
        full = [w for w in samples if float(w["seconds"]) >= 4]
        require([int(w["window"]) for w in samples] == list(range(1, len(samples)+1)) and
                sum(int(w["received"]) for w in samples) == int(r["received"]), "Mac interval coverage")
        yield row("macOS " + r["arch"], r["run"], mac_mode(r), r, 60, verified=r["received"],
                  missing=r["lost"], bad=r["bad_packets"], speed=r["mbit_s"], gap=r["max_gap_ms"],
                  mean=r["remaining_cpu_pct"], peak=r["peak_cpu_pct"], memory=float(r["peak_rss_bytes"])/2**20,
                  windows=[float(w["cpu_pct"]) for w in full], rates=[float(w["mbps"]) for w in full])


def render(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k,v in r.items()})
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("phone", type=Path)
    parser.add_argument("--check", action="store_true", help="verify the index without writing")
    args = parser.parse_args()
    rows = list(collect(args.folder, args.phone))
    dest = args.folder / "udp-trials.csv"
    text = render(rows)
    if args.check:
        require(dest.read_bytes() == text.encode(), "outdated UDP index")
    else:
        dest.write_bytes(text.encode())
    print(len(rows), "trials indexed,", sum(r["target_s"] >= 3600 for r in rows), "hour attempts")


if __name__ == "__main__":
    main()
