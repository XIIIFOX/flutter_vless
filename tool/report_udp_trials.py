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
    if max(mean, peak, max(windows), scheduler_peak or 0, short_peak or 0) >= 50:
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
    guarded = r.get("group_comparison") == "spill-guard"
    pressure = guarded or r.get("group_comparison") == "spill-pressure"
    candidate = r["mode"].endswith("-guard")
    require((guarded and (candidate or r["mode"].endswith("-spill"))
             and r.get("guard_enabled") == str(candidate))
            or (not guarded and not candidate and r.get("guard_enabled") != "True"),
            "Mac native spill guard mismatch")
    require(pressure == (r.get("pressure64_enabled") == "True"), "Mac pressure mismatch")
    return r["mode"] + ("/pressure64" if pressure else "")


def near(value, expected, tolerance=2e-6):
    """The sources round to six or seven places. Never round a CPU gate."""
    return abs(float(value) - expected) <= tolerance


def mac_coverage(r, samples):
    """Match the full transfer, including any fractional interval and final drain."""
    require(samples and bool(r["issues"]) == (r["passed"] == "False"), "Mac outcome")
    elapsed = cpu_time = 0.
    peak = 0.
    hits = 0
    for i, w in enumerate(samples, 1):
        dt, cpu = float(w["seconds"]), float(w["cpu_pct"])
        elapsed += dt
        cpu_time += dt * cpu
        peak = max(peak, cpu)
        hits += cpu >= 50
        require(int(w["window"]) == i and dt > 0 and near(w["end_s"], elapsed)
                and cpu >= 0 and 0 < int(w["rss_bytes"]) <= int(r["peak_rss_bytes"])
                and min(int(w["sent"]), int(w["received"])) >= 0
                and near(w["mbps"], int(w["received"]) * .01024 / dt), "Mac interval coverage")
    require(near(r["seconds"], elapsed) and near(r["remaining_cpu_pct"], cpu_time / elapsed)
            and near(r["peak_cpu_pct"], peak) and int(r["raw_ge50"]) == hits
            and all(sum(int(w[k]) for w in samples) == int(r[k]) for k in ("sent", "received")),
            "Mac interval totals")
    if r.get("group_comparison") == "spill-guard":
        keys = ("guard_enabled", "guard_waits", "guard_resumed", "guard_expired", "guard_cancelled",
                "guard_ns", "guard_max_ns", "pressure64_enabled", "spill_sent", "spill_seen",
                "spill_started", "spill_resumed", "spill_pending", "spill_peak")
        require(all(r[k] == samples[-1]["go_"+k] for k in keys), "Mac final guard counters")
        waits, resumed, expired, cancelled = [int(r["guard_"+k]) for k in
                                              ("waits", "resumed", "expired", "cancelled")]
        require(waits == resumed + expired + cancelled and
                r["guard_exercised"] == str(waits > 0) and
                int(r["spill_sent"]) - int(r["spill_seen"]) == int(r["spill_pending"]),
                "Mac unreconciled guard counters")
        if r["passed"] == "True":
            require(r["guard_verified"] == r["spill_verified"] == r["spill_rearmed"] == "True"
                    and expired == cancelled == int(r["spill_pending"]) == 0
                    and (r["guard_enabled"] == "True") == (waits > 0),
                    "Mac guard outcome")
    return [w for w in samples if float(w["seconds"]) >= 4]


def phone_coverage(r, samples):
    trial = r["trial"]
    seconds = float(r["seconds"])
    coverage = sum(float(w["dt"]) for w in samples)
    channels = r["hev_build"].startswith("channels")
    if channels:
        require(r["flows"] in ("1", "4", "8"), "invalid phone flow count")
    partial = 0
    require(len(samples) == int(r["windows"]) and coverage >= 49
            and near(r["active_s"], coverage, (len(samples) + 1) * .5e-6)
            and int(r["verifiedBytes"]) == 1280 * int(r["received"])
            and seconds > 0 and near(r["mbps"], int(r["verifiedBytes"]) * 8e-6 / seconds),
            "iPhone volume or active duration " + trial)
    previous = None
    for w in samples:
        start, end, dt = (float(w[k]) for k in ("start_s", "end_s", "dt"))
        require(0 <= start < end <= seconds + 2e-6 and 4 <= dt <= 6 and near(dt, end - start)
                and (previous is None or start == previous), "iPhone sample clock " + trial)
        previous = end
        # A channel SDK can report complete process time with no breakdown
        # for an absent worker. Preserve that failed measurement explicitly.
        missing = [k for k in ("go", "hev") if not w[k]]
        require(int(w["go_threads"]) >= 0 and (int(w["go_threads"]) == 0) == ("go" in missing)
                and int(w["missed_at_edges"]) >= 0 and int(w["left"]) >= 0
                and near(w["cpu"], float(w["user"]) + float(w["system"])), "iPhone CPU counters " + trial)
        if missing:
            require(channels and not w["other"] and all(not w[k+"_sys"] for k in missing),
                    "inconsistent missing iPhone components " + trial)
        else:
            require(near(w["cpu"], float(w["go"]) + float(w["hev"]) + float(w["other"]), 3e-6),
                    "iPhone CPU components " + trial)
        if int(w["missed_at_edges"]) or (channels and (int(w["left"]) or not w["go_sys"] or not w["hev_sys"])):
            partial += 1
        # Only whole 100 ms bins strictly inside this CPU interval are exported.
        first, count = int(w["first_bin"]), int(w["bins"])
        require(count > 0 and -1e-6 <= first / 10 - start <= .100001
                and -1e-6 <= end - (first + count) / 10 <= .100001, "iPhone bins " + trial)
        for side in ("sent", "received"):
            n = int(w[side + "_in_bins"])
            require(n >= 0 and near(w[side + "_mbps"], n * .1024 / count), "iPhone bin speed " + trial)
    cpu = [float(w["cpu"]) for w in samples]
    require(max(cpu) == float(r["cpu_peak"]) and sum(v >= 50 for v in cpu) == int(r["at_least_50"])
            and near(r["cpu"], sum(float(w["dt"]) * v for w, v in zip(samples, cpu)) / coverage)
            and partial == int(r["partial_attribution"])
            and all(sum(int(w[k + "_in_bins"]) for w in samples) <= int(r[k]) for k in ("sent", "received"))
            and (r["passed"] != "True" or (not partial and r["exact"] == r["rateOK"] == "True"
                 and all(r.get(k, "True") == "True" for k in ("queue_ok", "group_ok")))),
            "iPhone attribution or CPU summary " + trial)


def android_coverage(r, samples):
    trial = r["trial"]
    s, hz = int(r["seconds"]), int(r["ticks_hz"])
    one = [w for w in samples if w["step_s"] == "1"]
    full = [w for w in samples if w["step_s"] == "5"]
    require(0 < s <= 3600 and s % 5 == 0 and hz > 0 and int(r["cpu_windows"]) == s
            and int(r["planned"]) == 4096 * s and len(one) + len(full) == len(samples)
            and all(w["arm"] == r["arm"] for w in samples), "Android series " + trial)
    # Older captures have no per-window sender. The recipient and all CPU
    # counters must still agree exactly across both sampling intervals.
    counters = ["elapsed_ns", "verified", "tun_ticks", "client_ticks", "server_ticks"]
    if any(w["sent"] for w in samples):
        require(all(w["sent"] for w in samples) and sum(int(w["sent"]) for w in one) <= int(r["sent"]),
                "Android sender " + trial)
        counters.append("sent")
    for period, group in ((1, one), (5, full)):
        require([int(w["end_s"]) for w in group] == list(range(period, s+1, period)), "Android clock " + trial)
        for w in group:
            ns = int(w["elapsed_ns"])
            ticks = int(w["tun_ticks"]) + int(w["client_ticks"])
            require(ns > 0 and all(int(w[k]) >= 0 for k in counters) and near(w["elapsed_s"], ns / 1e9)
                    and near(w["cpu_pct"], ticks * 100_000_000_000 / (ns * hz))
                    and int(w["ge50"]) == (2_000_000_000 * ticks >= ns * hz), "Android interval " + trial)
        require(max(float(w["cpu_pct"]) for w in group) == float(r[f"peak_{period}s_pct"])
                and sum(int(w["ge50"]) for w in group) == int(r[f"ge50_{period}s"]), "Android peak " + trial)
    for i, w in enumerate(full):
        require(all(sum(int(v[k]) for v in one[5*i:5*i+5]) == int(w[k]) for k in counters),
                "Android 1s/5s mismatch " + trial)
    duration = sum(int(w["elapsed_ns"]) for w in one) / 1e9
    ticks = sum(int(w["tun_ticks"]) + int(w["client_ticks"]) for w in one)
    tail = int(r["after_last_sample"])
    elapsed = max(s, float(r["last_send_ms"]) / 1000, float(r["last_verified_ms"]) / 1000)
    complete = (all(800_000_000 <= int(w["elapsed_ns"]) <= 1_200_000_000 and int(w["verified"]) for w in one)
                and all(int(w["tun_ticks"]) and int(w["client_ticks"]) for w in full) and abs(duration - s) < .2)
    require(tail >= 0 and sum(int(w["verified"]) for w in full) + tail == int(r["verified"])
            and near(r["received_mbps"], int(r["verified"]) * .01024 / elapsed)
            and near(r["cpu_elapsed_s"], duration) and near(r["mean_pct"], ticks * 100 / (hz * duration))
            and r["complete"] == str(complete), "Android coverage " + trial)
    drain = int(r["drain_ticks"])
    last = one[-1]
    last_ticks = int(last["tun_ticks"]) + int(last["client_ticks"]) + drain
    denominator = hz * int(last["elapsed_ns"])
    require(drain >= 0 and near(r["last_1s_with_drain_pct"], last_ticks * 100_000_000_000 / denominator)
            and (r["passed"] != "True" or (complete and 2_000_000_000 * last_ticks < denominator
                 and r.get("by_deadline", "True") == "True" and int(r.get("last_live_socket_drops") or 0) == 0)),
            "Android drain or final decision " + trial)
    return full


WINDOWS_KEY = ("run", "runner", "worker", "ip", "duration_s")


def windows_coverage(r, samples, tcp):
    run, s = r["run"], int(r["duration_s"])
    failures = set(r["failures"].split())
    valid_etw = r["etw_valid"] == "True"
    require(s in (180, 3600) and len(samples)*5 == s and
            all(all(v[k] == r[k] for k in WINDOWS_KEY) for v in samples + tcp)
            and (r["passed"] == "True") == (not failures), "Windows identity or coverage " + run)
    offsets = (30, 90, 150) if s == 180 else (1200, 2400, 3300)
    require([w["wave"] for w in tcp] == ["1","2","3"] and
            [int(w["offset"]) for w in tcp] == list(offsets), "Windows TCP waves " + run)
    for w in tcp:
        # Older failed waves can lack all three volume counters.
        n = w["connections"]
        require(0 <= float(w["started_s"]) <= float(w["ended_s"]) and
                ((not n and w["error"] and not w["upload_bytes"] and not w["download_bytes"])
                 or (n and 0 <= int(n) <= 200 and int(w["upload_bytes"]) == int(n)*5120
                     and int(w["download_bytes"]) == int(n)*8192)), "Windows TCP volume " + run)
        if not w["error"]:
            require(n == "200" and 0 <= float(w["start_lag_max_ms"]) < 750,
                    "Windows TCP success " + run)
    tcp_ok = all(not w["error"] and float(w["ended_s"]) < s for w in tcp)
    require(tcp_ok == ("concurrent_tcp" not in failures), "Windows TCP decision " + run)
    require(r["etw_valid"] in ("True","False") and valid_etw == ("scheduler_coverage" not in failures)
            and ((r["etw_events_lost"] == "0" and not r["etw_reason"]) if valid_etw
                 else (r["etw_reason"] and not r["etw_peak"] and not r["etw_mean"])),
            "Windows ETW validity " + run)
    cpu, etw = [], []
    gaps = 0
    coverage = workers = cycles = True
    last = None
    for i, w in enumerate(samples, 1):
        begin, end, dt = (float(w[k]) for k in ("start_s", "end_s", "seconds"))
        delivered = int(w["verified"])
        require(0 <= begin < end and near(dt, end - begin) and
                (begin < 1 if last is None else begin == last) and abs(end - 5*i) <= 1
                and 0 <= delivered and int(w["sent"]) >= 0 and near(w["mbps"], delivered*.01024/dt),
                "Windows interval clock or delivery " + run)
        last = end
        wave = next((t["wave"] for t in tcp if float(t["started_s"]) < end and
                     float(t["ended_s"]) > begin), "0")
        require(w["wave"] == wave, "Windows wave timing " + run)
        cpu.append(float(w["process_cpu_pct"]))
        covered = not delivered or cpu[-1] > 0
        require(w["process_coverage"] == str(covered)
                and near(cpu[-1],float(w["xray_cpu_pct"])+float(w["tun2socks_cpu_pct"])),
                "Windows process CPU " + run)
        coverage &= covered
        for role in ("xray","tun2socks"):
            pct, count = float(w[role+"_cpu_pct"]), int(w[role+"_cycles"])
            require(pct >= 0 and count >= 0 and w[role+"_zero_ticks"] == str(pct == 0 and count > 0),
                    "Windows worker ticks " + run)
            workers &= pct > 0
            cycles &= count > 0
        gaps += w["xray_zero_ticks"] == "True" or w["tun2socks_zero_ticks"] == "True"
        if valid_etw:
            etw.append(float(w["schedule_cpu_pct"]))
            x, t = float(w["xray_sched_pct"]), float(w["tun2socks_sched_pct"])
            require(4000 <= float(w["schedule_ms"]) <= 6000 and min(x,t) > 0 and
                    near(etw[-1], x+t), "Windows ETW interval " + run)
        else:
            require(not any(w[k] for k in ("schedule_ms","schedule_cpu_pct","xray_sched_pct","tun2socks_sched_pct")),
                    "Windows invalid ETW retained as CPU " + run)
    tail = int(r["after_last_sample"])
    sent = sum(int(w["sent"]) for w in samples)
    require(tail >= 0 and sum(int(w["verified"]) for w in samples)+tail == int(r["verified"])
            and sent <= int(r["sent"]) and (r["passed"] != "True" or (sent == int(r["sent"]) and tail == 0)),
            "Windows delivery " + run)

    def summary(values, clock, mean, peak, hits):
        elapsed = [float(w[clock]) for w in samples]
        require(max(values) == float(r[peak]) and sum(v>=50 for v in values)==int(r[hits])
                and near(r[mean],sum(v*t for v,t in zip(values,elapsed))/sum(elapsed)),
                "Windows " + clock + " summary " + run)

    summary(cpu,"seconds","mean_cpu_pct","peak_cpu_pct","raw_ge50")
    if valid_etw:
        summary(etw,"schedule_ms","etw_mean","etw_peak","etw_ge50")
    checks = dict(cpu_coverage=coverage,worker_cpu_coverage=workers,cycle_coverage=cycles,cpu=max(cpu)<50,
                  scheduler_cpu=valid_etw and max(etw)<50,sampled_delivery=tail==0)
    require(all(ok == (name not in failures) for name,ok in checks.items()), "Windows CPU or delivery gates " + run)
    return max(etw) if valid_etw else None, gaps


def collect(folder, phone):
    for r, samples in paired(phone, "iphone-udp", "iphone-windows", ["trial"]):
        phone_coverage(r, samples)
        mode = "/".join((r["arm"], r["hev_build"], r["port"]))
        if r["hev_build"].startswith("channels"):
            mode += "/" + r["flows"] + "flow"
        yield row("iPhone 13 Pro Max", r["trial"], mode,
                  r, 60, verified=r["received"], missing=r["lost"], bad=r["badPackets"], speed=r["mbps"],
                  gap=max(float(r["maxGapMs"]), float(r.get("max_flow_gap_ms", 0))),
                  mean=r["cpu"], peak=r["cpu_peak"], memory=r["peak_mib"], worker_gaps=int(r["partial_attribution"]),
                  windows=[float(w["cpu"]) for w in samples], rates=[float(w["received_mbps"]) for w in samples])

    for kind in ("android-udp", "android-udp-pressure"):
        for r, samples in paired(folder, kind+"-trials", kind+"-windows", ["trial"]):
            s = int(r["seconds"])
            full = android_coverage(r, samples)
            p1, p5 = float(r["peak_1s_pct"]), float(r["peak_5s_pct"])
            mode = "reader-delay" if int(r.get("induced_pause_us") or 0) > 0 else r.get("pressure", "standard")
            yield row("Android emulator", r["trial"], r["arm"] + "/" + mode,
                      r, s, verified=r["verified"], missing=r["missing"], bad=r["bad"], speed=r["received_mbps"],
                      gap=r["max_gap_ms"], mean=r["mean_pct"], peak=max(p1,p5), short_peak=p1,
                      memory=r["peak_rss_mib"], windows=[float(w["cpu_pct"]) for w in full],
                      rates=[int(w["verified"]) * 1280 * 8 * 1000 / int(w["elapsed_ns"]) for w in full])

    waves = defaultdict(list)
    for w in read(folder, "windows-waves"):
        waves[w["run"]].append(w)
    for r, samples in paired(folder, "windows-sustained", "windows-intervals", WINDOWS_KEY):
        s = int(r["duration_s"])
        tcp = waves.pop(r["run"], [])
        scheduler_peak, worker_gaps = windows_coverage(r,samples,tcp)
        yield row(r["runner"], r["run"], r["ip"]+"/"+r["worker"], r, s, verified=r["verified"],
                  missing=r["missing"], bad=r["bad"], speed=r["received_mbps"], gap=r["max_verification_gap_ms"],
                  mean=r["mean_cpu_pct"], peak=r["peak_cpu_pct"], memory=r["peak_rss_mib"],
                  windows=[float(w["process_cpu_pct"]) for w in samples], rates=[float(w["mbps"]) for w in samples],
                  scheduler_peak=scheduler_peak, worker_gaps=worker_gaps,
                  tcp="/".join(w["error"] or w["connections"] for w in tcp))
    require(not waves, "unmatched TCP waves")

    for r, samples in paired(folder, "macos-trials", "macos-intervals", ["run", "arch", "mode"]):
        full = mac_coverage(r, samples)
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
