"""Join sanitized per-platform UDP tables. This is a measurement index, not release approval."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import accumulate
import csv
import io
import json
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


MAC_CREDIT = ("spill-credit", "spill-credit-single", "spill-credit-buffer")


def mac_mode(r):
    # Keep deliberately reduced queue limits distinct in the combined
    # table. Otherwise the diagnostics look like the ordinary 256-slot arm.
    comparison = r.get("group_comparison")
    guarded = comparison in ("spill-guard", *MAC_CREDIT)
    pressure = comparison in ("spill-guard", "spill-pressure", "spill-credit", "spill-credit-buffer")
    candidate = r["mode"].endswith("-guard")
    require((guarded and (candidate or r["mode"].endswith("-spill"))
             and r.get("guard_enabled") == str(candidate))
            or (not guarded and not candidate and r.get("guard_enabled") != "True"),
            "Mac native spill guard mismatch")
    require(pressure == (r.get("pressure64_enabled") == "True"), "Mac pressure mismatch")
    suffix = "/pressure64" if pressure else ""
    if comparison in MAC_CREDIT:
        require(r["reader_stall"] == "True" and r["guard_credit"] == str(candidate),
                "Mac reader policy")
        suffix += "/reader-stalls"
        if comparison == "spill-credit-buffer":
            suffix += "/buffer1MiB"
    return r["mode"] + suffix


def mac_credit(r, samples):
    mac_mode(r)
    enlarged = r["group_comparison"] == "spill-credit-buffer"
    previous = [0, 0, 0]
    for w in samples:
        delays = json.loads(w["go_reader_ns"])
        require(isinstance(delays, list) and len(delays) == 3 and
                all(type(t) is int and (not old or old == t) and (not t or minimum <= t < 10**9)
                    for t, old, minimum in zip(delays, previous, (60000000, 85000000, 115000000)))
                and all(not t or i == 0 or delays[i-1] for i,t in enumerate(delays))
                and all(w["go_"+k] == r[k] for k in ("pressure64_enabled","guard_credit","reader_stall")),
                "Mac reader pause timeline")
        previous = delays
        if enlarged or r.get("read8_sockets") or w.get("go_read8_sockets"):
            keys = ("read8_buffer","read8_sockets","read8_failures","read8_before","read8_after")
            require(all(w["go_"+k] == r[k] for k in keys) and r["read8_buffer"] == str(enlarged)
                    and r["read8_sockets"] == "1" and r["read8_failures"] == "0"
                    and int(r["read8_before"]) > 0 and int(r["read8_after"]) ==
                    max(int(r["read8_before"]), 1048576 if enlarged else 0), "Mac UDP socket budget")
    require(all(previous) and previous == json.loads(r["reader_ns"]), "Mac reader pause totals")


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
    if r.get("group_comparison") in MAC_CREDIT:
        mac_credit(r, samples)
    if r.get("group_comparison") in ("spill-guard", *MAC_CREDIT):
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


def phone_controls(r, samples, target, flows, provider):
    """Check each fresh channel client and pair both process clocks on the same edges."""
    name, count = r["trial"], int(r["flows"])
    seconds = float(r["seconds"])
    require(count in (1, 4, 8) and len(flows) == count and r["arm"] == "queue"
            and r["hev_build"] in ("channels-wait", "channels-wait-group")
            and int(r["peer_success"]) == int(r["peer_attempts"]) == count
            and int(r["sent"]) + int(r["unsent"]) == target * 4096, "iPhone path or target " + name)
    for i, f in enumerate(flows, 1):
        sent, received = int(f["sent"]), int(f["received"])
        require(int(f["flow"]) == i and int(f["flows"]) == count
                and sent + int(f["unsent"]) == target * 4096 // count
                and received + int(f["lost"]) == sent and int(f["verifiedBytes"]) == 1280 * received
                and 0 <= int(f["wrongClient"]) <= int(f["badPackets"])
                and 0 <= float(f["maxGapMs"]) < math.inf, "iPhone client accounting " + name)
    for k in ("sent", "received", "unsent", "lost", "duplicates", "reordered",
              "badPackets", "verifiedBytes", "wrongClient"):
        counts = [int(f[k]) for f in flows]
        require(min(counts) >= 0 and sum(counts) == int(r["wrong_client" if k == "wrongClient" else k]),
                "iPhone client totals " + name)
    require(max(float(f["maxGapMs"]) for f in flows) == float(r["max_flow_gap_ms"])
            and len(samples) == len(provider), "iPhone provider or flow coverage " + name)
    for i,(w,p) in enumerate(zip(samples, provider)):
        a,b = float(p["shift_start_ms"]),float(p["shift_end_ms"])
        require(int(p["window"]) == i+1 and w["start_s"] == p["start_s"] and w["end_s"] == p["end_s"]
                and (not i or provider[i-1]["shift_end_ms"] == p["shift_start_ms"])
                and max(abs(a),abs(b)) <= 10 and near(p["provider_dt"],float(w["dt"])+(b-a)/1000)
                and p["cpu_pct"] == w["cpu"] and p["go_pct"] == w["go"] and p["hev_pct"] == w["hev"]
                and p["missed"] == w["missed_at_edges"] and 0 <= float(p["provider_cpu_pct"]) < math.inf
                and near(p["cpu_delta_pp"],float(p["provider_cpu_pct"])-float(w["cpu"]))
                and 0 < float(p["footprint_mib"]) <= float(r["peak_mib"]), "iPhone provider clock " + name)
    peak = max(float(p["provider_cpu_pct"]) for p in provider)
    if r["passed"] == "True":
        require(abs(seconds-target) < 1 and float(r["active_s"]) >= target-11
                and float(samples[0]["start_s"]) <= 6 and float(samples[-1]["end_s"]) >= seconds-6
                and float(r["cpu_peak"]) < 50 and peak < 50 and float(r["mbps"]) >= 41.93
                and max(float(r[k]) for k in ("maxGapMs","max_flow_gap_ms","maxSendGapMs")) < 1000
                and not any(int(r[k]) for k in ("send_errno","receive_errno","wrong_client","lost",
                    "badPackets","unsent","duplicates","reordered","queue_errors","queue_stale","queue_disposed"))
                and int(r["queue_active"]) == count and int(r["queue_popped"]) == int(r["queue_queued"])
                and int(r["queue_heads"])+int(r["queue_queued"]) == int(r["peer_writes"]) == int(r["sent"])+count
                and all(p["ready"] == p["hev_running"] == "True" and int(p["down_packets"]) > 0
                        and int(p["down_bytes"]) == int(p["down_packets"])*1312
                        and p["up_packets"] == p["up_bytes"] == "0" for p in provider),
                "iPhone incomplete load " + name)
        if r["hev_build"].endswith("-group"):
            require(r["group_enabled"] == "True" and int(r["group_packets"]) + int(r["group_scalar"])
                    == int(r["peer_writes"]), "iPhone grouped delivery " + name)
    return peak


def phone_go(r, edges, snapshots):
    # The first and last journal entries anchor the measured process.
    seq = [1, *range(13, len(edges), 12), len(edges)]
    require(len(snapshots) == int(r["runtime_rows"]) == len(seq)
            and float(snapshots[0]["elapsed_s"]) <= 0
            and float(snapshots[-1]["elapsed_s"]) >= float(r["seconds"]), "iPhone Go coverage")
    keys = ("gc_cycles","gc_cpu_seconds","heap_allocated_total_bytes","gc_mark_assist_cpu_seconds",
            "peer_writes","queue_popped","queue_queued","queue_heads","queue_errors","queue_stale",
            "queue_disposed","gc_limiter_last_enabled_cycle")
    group = ("group_calls","group_offered","group_packets","group_scalar") if r.get("group_enabled") else ()
    keys += group
    for i,(tick,g) in enumerate(zip(seq, snapshots)):
        t = float(g["elapsed_s"])
        kind = 1 if not i else 2 if tick == len(edges) else 0
        require(int(g["seq"]) == tick and int(g["kind"]) == kind
                and -1e-6 <= t - edges[tick-1] <= 1.000001
                and (not i or t > float(snapshots[i-1]["elapsed_s"]))
                and all(0 <= float(g[k]) < math.inf and
                        (not i or float(g[k]) >= float(snapshots[i-1][k])) for k in keys)
                and 0 < float(g["live_mib"]) <= float(g["go_mib"]) and int(g["goroutines"]) > 0,
                "iPhone Go clock or counters")
        if r["passed"] == "True" and not kind and 0 < t < float(r["seconds"]):
            require(g["udp_pairs"] == r["flows"], "iPhone channel count")
    first,last = snapshots[0], snapshots[-1]
    require(int(r["gc"]) == int(last["gc_cycles"])-int(first["gc_cycles"])
            and near(r["gc_s"],float(last["gc_cpu_seconds"])-float(first["gc_cpu_seconds"]))
            and near(r["alloc_mib"],(int(last["heap_allocated_total_bytes"])-int(first["heap_allocated_total_bytes"]))/2**20)
            and all(last[k] == r[k] for k in ("live_mib","go_mib","peer_writes","queue_heads","queue_popped",
                                              "queue_queued","queue_errors","queue_stale","queue_disposed")+group),
            "iPhone Go summary")


def phone_soak(r, samples, target, provider_peak, brackets, go, minutes):
    """Use unclipped process intervals for peaks. Keep 100 ms delivery bins separate."""
    duration = float(r["seconds"])
    require(target == int(r["target_s"]) and target in (180,3600) and
            3 <= len(brackets)+1 == int(r["sample_rows"]) <= target//5+32
            and float(brackets[0]["start_s"]) <= 0 and float(brackets[-1]["end_s"]) >= duration,
            "iPhone journal anchors")
    edges = [float(brackets[0]["start_s"])]
    active = []
    for i,b in enumerate(brackets,1):
        start,end,dt = (float(b[k]) for k in ("start_s","end_s","dt"))
        overlaps = end > 0 and start < duration
        require(int(b["window"]) == i and b["overlaps"] == str(overlaps)
                and start == edges[-1] and start < end and 0 < dt <= 6 and near(dt,end-start)
                and (dt >= 4 or i in (1,len(brackets)))
                and min(float(b["user"]),float(b["system"])) >= 0
                and near(b["cpu"],float(b["user"])+float(b["system"])), "iPhone bracket clock or CPU")
        edges.append(end)
        if overlaps:
            active.append(b)
    # No setup or drain intervals in the full-window mean, no clipped CPU
    # at either edge. A fully enclosed measurement must match both logs.
    inside = [b for b in active if float(b["start_s"]) >= 0 and float(b["end_s"]) <= duration]
    require(len(inside) == len(samples) and all(all(b[k] == w[k] for k in b if k not in ("window","overlaps"))
            for b,w in zip(inside,samples)), "iPhone journal and CPU windows")
    peak = max(float(b["cpu"]) for b in active)
    partial = sum(bool(int(b["missed_at_edges"]) or int(b["left"]) or not b["go_sys"] or
                       not b["hev_sys"]) for b in active)
    require(peak == float(r["bracket_peak_pct"]) and partial == int(r["bracket_partial"])
            and partial >= int(r["partial_attribution"])
            and provider_peak == float(r["provider_peak_pct"])
            and near(r["min_window_mbps"],min(float(w["received_mbps"]) for w in samples))
            and int(r["below_41_93"]) == sum(int(w["received_in_bins"])*1024 <
                int(w["bins"])*419300 for w in samples), "iPhone interval summary")
    phone_go(r, edges, go)
    require(all(r[k] in ("True","False") for k in ("provider_clock_ok","provider_cpu_ok","process_cpu_ok"))
            and (r["process_cpu_ok"] == "False" or peak < 50)
            and (r["provider_cpu_ok"] == "False" or provider_peak < 50)
            and (r["passed"] == "False" or all(r[k]=="True" for k in
                 ("provider_clock_ok","provider_cpu_ok","process_cpu_ok"))), "iPhone independent CPU limits")
    n = target//60
    require(len(minutes) in (n,n+1), "iPhone minute coverage")
    for i,m in enumerate(minutes):
        tx,rx = int(m["sent"]),int(m["received"])
        require(m["tail"] == str(i==n) and int(m["minute"]) == i+1 and min(tx,rx)>=0,
                "iPhone minute order")
        if i==n:
            require(not m["mbit_s"] and tx+rx>0 and duration >= target-1e-5
                    and (not tx or int(r["sent"])*.01024/float(r["offeredMbps"]) >= target-1e-5),
                    "iPhone spurious delivery tail")
        else:
            # CPU windows only select a subset of the full 100 ms bins.
            # They can constrain a minute's total, never reconstruct it.
            contained = [w for w in samples if int(w["first_bin"]) >= i*600 and
                         int(w["first_bin"])+int(w["bins"]) <= (i+1)*600]
            require(near(m["mbit_s"],rx*.01024/60) and
                    sum(int(w["sent_in_bins"]) for w in contained) <= tx and
                    sum(int(w["received_in_bins"]) for w in contained) <= rx, "iPhone minute coverage or speed")
    require(all(sum(int(m[k]) for m in minutes)==int(r[k]) for k in ("sent","received")),
            "iPhone minute volume")
    require(r["passed"] != "True" or (peak < 50 and not partial and r["paired_ok"] == r["active_pairs_ok"] == "True"
            and float(r["offeredMbps"]) >= 41.93), "iPhone journal verdict")
    return peak, partial


def added_phones(folder, seen, hourly):
    for directory, long in (("phone",False),("phone-soak",True)):
        base = folder/directory
        sides = ("flows","provider") + (("brackets","go","minutes") if long else ())
        groups = {}
        for name in sides:
            groups[name] = defaultdict(list)
            for record in read(base,"iphone-"+name):
                groups[name][record["trial"]].append(record)
        for r,samples in paired(base,"iphone-udp","iphone-windows",["trial"]):
            trial = r["trial"]
            require(trial and trial not in seen and ("target_s" in r) == long, "duplicate or mislabeled iPhone trial")
            seen.add(trial)
            target = int(r["target_s"]) if long else 60
            phone_coverage(r,samples)
            side = {k:v.pop(trial,[]) for k,v in groups.items()}
            provider = phone_controls(r,samples,target,side["flows"],side["provider"])
            peak, partial = float(r["cpu_peak"]), int(r["partial_attribution"])
            if long:
                peak,partial = phone_soak(r,samples,target,provider,side["brackets"],side["go"],side["minutes"])
                if hourly is not None:
                    hourly[trial] = (samples,side)
            yield row("iPhone 13 Pro Max",trial,"/".join((r["arm"],r["hev_build"],r["port"],r["flows"]+"flow")),
                      r,target,verified=r["received"],missing=r["lost"],bad=r["badPackets"],speed=r["mbps"],
                      gap=max(float(r[k]) for k in ("maxGapMs","max_flow_gap_ms","maxSendGapMs")),
                      mean=r["cpu"],peak=max(peak,provider),memory=r["peak_mib"],worker_gaps=partial,
                      windows=[float(w["cpu"]) for w in samples],rates=[float(w["received_mbps"]) for w in samples])
        require(not any(groups.values()),"unmatched extra iPhone evidence in "+directory)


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


ANDROID_TIMERS = ("client-pool32", "client-uplink2")
ANDROID_FIN = tuple(timer + "-fin-" + state for timer in ANDROID_TIMERS for state in ("off", "on"))
ANDROID_COMBINED = ("combined", "half-close", *ANDROID_TIMERS, *ANDROID_FIN)
# Keep the evidence tied to the measured V3 overlay and published Xray even
# when a later fixture changes its own current build pins.
ANDROID_TUN = "3c35c7e40230a1ae6beb63a36258d0f597d8c75b3917434f00d071f7294187bc"
ANDROID_XRAY = "6a4ef2ad1ae4294a111fb2726a9331193bad5b6216a7bdde92156e35bd01ce48"
ANDROID_FIN_CLIENT = "585498e3566cc25e6d0d044f84af3c0f7fe71f56fdce6dd68f5e1700f879a1c8"


def android_fin(mode, r):
    base, _, arm = mode.partition("-fin-")
    if not arm:
        require(not any(k.startswith("fin_") for k in r), "unexpected FIN receipt")
        return base
    require(mode in ANDROID_FIN and r["fin_mode"] == "fin-"+arm
            and len(ANDROID_FIN_CLIENT) == 64 and r["fin_client_sha256"] == ANDROID_FIN_CLIENT
            and min(int(r[k]) for k in ("fin_ok","fin_errors")) >= 0,
            "Android FIN client mismatch")
    if r["passed"] == "True":
        require(r["fin_errors"] == "0" and r["fin_ok"] == ("600" if arm == "on" else "0"),
                "Android unsuccessful FIN marked as passed")
    return base


def android_drops(r, drops):
    roles = ("origin", "server", "client", "tun", "sink")
    require(len(drops) >= 3 and drops[0]["stage"] == "before" and drops[-1]["stage"] == "after",
            "Android socket coverage")
    for field in ("guest_in_errors", "guest_rcvbuf_errors"):
        values = [int(d[field]) for d in drops]
        require(values[0] >= 0 and values == sorted(values)
                and values[-1] - values[0] == int(r[field + "_delta"]), "Android guest drops")
    live = []
    previous = 0
    for d in drops[1:-1]:
        require(previous < float(d["stage"]) <= int(r["seconds"]) + .5, "Android socket observation order")
        previous = float(d["stage"])
        counts = [d[role + "_drops"] for role in roles]
        if all(counts):
            values = list(map(int, counts))
            require(sum(values) == int(d["socket_drop_total"]) and min(values) >= 0
                    and (not live or all(a <= b for a,b in zip(live[-1], values))), "Android socket losses")
            live.append(values)
        else:
            require(not d["socket_drop_total"] and all(int(v) >= 0 for v in counts if v),
                    "Android partial socket totals")
    require(live and len(live) == int(r["socket_samples"]) and sum(live[-1]) == int(r["last_live_socket_drops"]),
            "Android drop summary")


def android_tcp(mode, r, samples, full, *, waves, tcp, phases, drops):
    """Match all 600 slots with the phase table and one- and five-second samples."""
    seconds = int(r["seconds"])
    half = mode == "half-close"
    timer = android_fin(mode, r)
    paired_control = timer in ANDROID_TIMERS
    require(mode in ANDROID_COMBINED and seconds in (120, 3600)
            and r["scope"] == ("hour" if seconds == 3600 else "screen")
            and r["arm"] == "candidate" and r["tun_sha256"] == ANDROID_TUN
            and r["xray_sha256"] == ANDROID_XRAY and r["pressure"] == "steady"
            and r["paced"] == "True" and int(r["server_request"]) == 262144
            and int(r["planned_pause_ms"]) == float(r["source_pause_ms"]) == 0
            and r.get("tcp_client_half_close") == ("True" if half else None)
            and r.get("tcp_client_control") == (timer if paired_control else None)
            and r.get("tcp_slots") == ("32" if paired_control else None)
            and r.get("tcp_client_uplink_only_s") == ("2" if timer == "client-uplink2" else None),
            "Android mixed workload identity")
    require(len(waves) == 3 and len(tcp) == len(phases) == 600, "Android TCP volume")
    android_drops(r, drops)
    offsets = (1200, 2400, 3300) if seconds == 3600 else (10, 40, 70)
    one = [w for w in samples if w["step_s"] == "1"]
    edges = list(accumulate((int(w["elapsed_ns"]) for w in one), initial=0))
    # The first process sample precedes UDP start by less than 200 ms. Each
    # scheduled edge and observed event must admit the SAME origin offset.
    lower, upper = 0, 199_999_999

    def align(sample, event):
        nonlocal lower, upper
        require(1 <= sample <= seconds, "Android TCP sample index")
        lower = max(lower, edges[sample-1] + 1 - event)
        upper = min(upper, edges[sample] - event)

    def ns(ms):
        t = float(ms)
        require(0 <= t < 2**63/1e6 and near(t, round(t*1e6)/1e6, 1e-8), "Android TCP millisecond field")
        return round(t*1e6)

    starts, completions, spans, verified = Counter(), [], [], []
    for wave, (summary, offset) in enumerate(zip(waves, offsets), 1):
        ids = [i for i,w in enumerate(one, 1) if int(w["wave"]) == wave]
        require(ids and ids == list(range(ids[0], ids[-1]+1)) and int(summary["wave"]) == wave
                and int(summary["offset_s"]) == offset, "Android TCP wave label")
        start, stop = offset*10**9, (offset+20)*10**9
        lower = max(lower, edges[ids[0]-1] - start)
        upper = min(upper, edges[ids[0]] - start - 1)
        align(ids[-1], stop)
        group = one[ids[0]-1:ids[-1]]
        counts, peak = Counter(), Counter()
        last = stop
        for slot in range(200):
            i = (wave-1)*200 + slot
            a, p = tcp[i], phases[i]
            status = a["status"]
            good = status == "verified"
            kind = "reuse" if 100 <= slot < 120 else "original" if slot < 20 else "fresh"
            due = start + slot*100_000_000
            late, total = ns(a["late_ms"]), ns(a["total_ms"])
            require(a["wave"] == p["wave"] == str(wave) and a["slot"] == p["slot"] == str(slot)
                    and a["kind"] == kind and ns(a["planned_ms"]) == due
                    and status in ("verified","late","bind","connect","exchange")
                    and a["timeout"] in ("True","False") and p["client_half_close"] == str(half)
                    and p["verified"] == str(good) and p["ge1s"] == str(total >= 10**9)
                    and ns(p["total_ms"]) == total and a["payload_ms"] == p["payload_ms"]
                    and (late >= 100_000_000) == (status == "late"), "Android TCP slot")
            peak["late"] = max(peak["late"], late)
            peak["total"] = max(peak["total"], total)
            connect = ns(a["connect_ms"]) if a["connect_ms"] else None
            body = ns(a["payload_ms"]) if a["payload_ms"] else None
            require((connect is not None) == (good or status == "exchange")
                    and (connect is None or connect <= total)
                    and ((body is None and not p["post_payload_ms"]) or
                         (body is not None and connect is not None and connect <= body <= total
                          and ns(p["post_payload_ms"]) == total - body)), "Android TCP payload timing")
            if p["shutdown_ms"]:
                require(half and connect is not None and connect <= ns(p["shutdown_ms"]) <=
                        (total if body is None else body), "Android client shutdown")
            if p["eof_wait_ms"] or p["local_close_ms"]:
                require(half and body is not None and ns(p["eof_wait_ms"]) + ns(p["local_close_ms"]) ==
                        total - body, "Android EOF timing")
            if a["sample_1s"]:
                index = int(a["sample_1s"])
                align(index, due + late)
            else:
                require(status == "late", "Android TCP clock")
                lower = max(lower, edges[-1] + 1 - due - late)
            if status == "late":
                require(total == 0 and a["timeout"] == "False", "Android missed slot")
                counts["missed_slots"] += 1
                continue
            starts[index] += 1
            last = max(last, due + late + total)
            if good:
                require(body is not None and a["timeout"] == "False"
                        and (not half or (p["shutdown_ms"] and p["eof_wait_ms"])), "Android verified TCP")
                peak["connect"] = max(peak["connect"], connect)
                peak["payload"] = max(peak["payload"], body)
                completions.append(due + late + total)
                counts["repeat_ok" if kind == "reuse" else "fresh_ok"] += 1
            else:
                timeout = status == "connect" and a["timeout"] == "True"
                counts["connect_timeouts" if timeout else "other_errors"] += 1
        passed = (counts["fresh_ok"] == 180 and counts["repeat_ok"] == 20 and peak["total"] < 10**9
                  and all(int(w["verified"]) and w["ge50"] == "0" for w in group)
                  and min(ns(r["last_send_ms"]), ns(r["last_verified_ms"])) >= stop)
        require(summary["passed"] == str(passed)
                and all(int(summary[k]) == counts[k] for k in
                        ("fresh_ok","repeat_ok","connect_timeouts","other_errors","missed_slots"))
                and all(ns(summary["max_"+key+"_ms"]) == peak[key] for key in ("late","connect","payload","total"))
                and near(summary["peak_1s_pct"], max(float(w["cpu_pct"]) for w in group))
                and near(summary["peak_rss_mib"], max(float(w["rss_mib"]) for w in group))
                and near(summary["min_udp_mbps"], min(int(w["verified"])*10240000/int(w["elapsed_ns"]) for w in group)),
                "Android TCP wave outcome")
        spans.append((ids[0], last))
        verified.append(str(counts["fresh_ok"] + counts["repeat_ok"]))

    # Map completions in timestamp order. No assumption that requests finish
    # in issue order, particularly after a retry of the same source port.
    completions.sort()
    seen = 0
    for i,w in enumerate(one, 1):
        n = int(w["tcp_verified"])
        require(int(w["tcp_attempts"]) == starts[i] and 0 <= n <= len(completions)-seen
                and 0 <= int(w["wave"]) <= 3, "Android TCP sample counters")
        for t in completions[seen:seen+n]:
            align(i, t)
        seen += n
    require(seen == len(completions) and lower <= upper, "Android TCP clock or completion count")
    for i,w in enumerate(full):
        block = one[5*i:5*i+5]
        require(all(int(w[k]) == sum(int(v[k]) for v in block) for k in ("tcp_attempts","tcp_verified"))
                and int(w["wave"]) == max(int(v["wave"]) for v in block), "Android TCP 1s/5s mismatch")
        # A late EOF can extend into the next sample. Exclude the whole
        # possible overlap, including pending failures, from quiet cost.
        w["tcp_overlap"] = any(5*i+5 >= first and edges[5*i] < end + upper for first,end in spans)
    ok = sum(w["passed"] == "True" for w in waves)
    require(ok == int(r["tcp_waves_ok"]) and int(r["tcp_replies"]) >= 0 and int(r["tcp_peer_errors"]) >= 0
            and r["by_deadline"] == str(max(ns(r["last_send_ms"]), ns(r["last_verified_ms"])) <= seconds*10**9)
            and all(
        sum(int(w[k]) for w in waves) == int(r["tcp_"+k])
        for k in ("fresh_ok","repeat_ok","connect_timeouts","other_errors","missed_slots")),
        "Android TCP summary")
    require(r["passed"] != "True" or (ok == 3 and int(r["tcp_replies"]) == 600 and int(r["tcp_peer_errors"]) == 0
            and int(r["verified"]) == seconds*4096 and not any(int(r[k]) for k in
                ("duplicates","bad","reordered","ge50_1s","ge50_5s"))
            and max(float(r["max_gap_ms"]),float(r["max_send_gap_ms"])) < 1000
            and max(ns(r["last_send_ms"]), ns(r["last_verified_ms"])) <= seconds*10**9),
            "Android mixed success")
    return "/".join(verified)


def android_series(folder, extra=None):
    """Legacy UDP and pressure inputs stay mandatory. Each mixed set is optional as a whole."""
    if extra is not None:
        require(extra.is_dir(), "missing Android input directory")
    seen = set()
    apks = {}
    for mode in ("", "pressure", *ANDROID_COMBINED):
        mixed = mode in ANDROID_COMBINED
        base = extra if mixed and extra is not None else folder
        prefix = "android-udp" + ("-" + mode if mode else "")
        groups = {}
        if mixed:
            names = ("trials", "windows", "waves", "tcp", "phases", "drops")
            present = [(base / f"{prefix}-{k}.csv").is_file() for k in names]
            if not any(present):
                continue
            require(all(present), "incomplete Android evidence for " + mode)
            for name in names[2:]:
                groups[name] = defaultdict(list)
                for record in read(base, prefix+"-"+name):
                    groups[name][record["trial"]].append(record)
        for r, samples in paired(base, prefix+"-trials", prefix+"-windows", ["trial"]):
            trial = r["trial"]
            require(trial and trial not in seen, "duplicate Android trial " + trial)
            seen.add(trial)
            full = android_coverage(r, samples)
            tcp = None
            if mixed:
                apk = r["apk_sha256"]
                require(len(apk) == 64 and all(v in "0123456789abcdef" for v in apk)
                        and apks.setdefault(apk, mode) == mode, "Android APK control conflict")
                tcp = android_tcp(mode, r, samples, full, **{k:g.pop(trial, []) for k,g in groups.items()})
            label = mode if mixed else r.get("pressure", "standard")
            if not mixed and int(r.get("induced_pause_us") or 0) > 0:
                label = "reader-delay"
            yield label, r, samples, full, tcp
        require(not any(groups.values()), "unmatched Android evidence for " + mode)
    require(extra is None or apks, "no mixed Android tables in requested directory")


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


def collect(folder, phone, android_dir=None, *, android_samples=None, progress_dir=None, phone_samples=None):
    require(not (android_dir and progress_dir), "supply just one progress directory")
    seen_phones = set()
    for r, samples in paired(phone, "iphone-udp", "iphone-windows", ["trial"]):
        seen_phones.add(r["trial"])
        phone_coverage(r, samples)
        mode = "/".join((r["arm"], r["hev_build"], r["port"]))
        if r["hev_build"].startswith("channels"):
            mode += "/" + r["flows"] + "flow"
        yield row("iPhone 13 Pro Max", r["trial"], mode,
                  r, 60, verified=r["received"], missing=r["lost"], bad=r["badPackets"], speed=r["mbps"],
                  gap=max(float(r["maxGapMs"]), float(r.get("max_flow_gap_ms", 0))),
                  mean=r["cpu"], peak=r["cpu_peak"], memory=r["peak_mib"], worker_gaps=int(r["partial_attribution"]),
                  windows=[float(w["cpu"]) for w in samples], rates=[float(w["received_mbps"]) for w in samples])

    if progress_dir:
        yield from added_phones(progress_dir, seen_phones, phone_samples)

    for mode, r, samples, full, tcp in android_series(folder, progress_dir or android_dir):
        s = int(r["seconds"])
        if android_samples is not None and s == 3600:
            android_samples.extend(samples)
        p1, p5 = float(r["peak_1s_pct"]), float(r["peak_5s_pct"])
        result = row("Android emulator", r["trial"], r["arm"] + "/" + mode,
                     r, s, verified=r["verified"], missing=r["missing"], bad=r["bad"], speed=r["received_mbps"],
                     gap=r["max_gap_ms"], mean=r["mean_pct"], peak=max(p1,p5), short_peak=p1, tcp=tcp,
                     memory=r["peak_rss_mib"], windows=[float(w["cpu_pct"]) for w in full],
                     rates=[int(w["verified"]) * 1280 * 8 * 1000 / int(w["elapsed_ns"]) for w in full])
        # All 600 replies can arrive while the final EOF exceeds the deadline.
        if tcp == "200/200/200" and (r["tcp_waves_ok"] != "3" or r["tcp_replies"] != "600"
                                    or r["tcp_peer_errors"] != "0"):
            result["flags"] = (result["flags"] + " tcp").strip()
        yield result

    identities = set()
    for base in (folder, progress_dir):
        if base is None:
            continue
        for result in desktops(base, current=base == progress_dir):
            key = result['platform'], result['trial'], result['mode']
            require(key not in identities, f"duplicate desktop {key}")
            identities.add(key)
            yield result
    if progress_dir:
        from report_mac_udp_soaks import trials
        yield from trials(progress_dir)


def windows_second_peak(r, samples, seconds):
    """Keep 1 s ETW distinct from the 5 s process and scheduler clocks."""
    failures = set(r["failures"].split())
    if not seconds:
        require(not any(f.startswith("scheduler_second_") for f in failures), "missing ETW seconds")
        return None
    require(len(samples) == 36 and r["etw_valid"] == "True", "ETW seconds without pilot")
    hz = int(seconds[0]["frequency"])
    duration = int(seconds[-1]["end"])
    require(hz > 0 and near(sum(float(s["schedule_ms"])/1000 for s in samples), duration/hz),
            "ETW duration mismatch")
    active = []
    totals = [0,0]
    covered = True
    for i, w in enumerate(seconds):
        x, t = int(w["xray_ticks"]), int(w["tun2socks_ticks"])
        begin, end = int(w["begin"]), int(w["end"])
        dt = end-begin
        require(all(r[k] == w[k] for k in ("run","runner","worker","ip","passed","failures"))
                and w["second"] == str(i+1) and int(w["frequency"]) == hz
                and begin == i*hz and end == min(duration,begin+hz)
                and 0 < dt == int(w["duration_ticks"]) and min(x,t) >= 0
                and near(w["start_s"],begin/hz) and near(w["end_s"],end/hz)
                and w["full"] == str(dt==hz) and w["ge50"] == str(2*(x+t)>=dt)
                and near(w["cpu_pct"],100*(x+t)/dt) and near(w["xray_pct"],100*x/dt)
                and near(w["tun2socks_pct"],100*t/dt), "invalid ETW second")
        totals[0] += x
        totals[1] += t
        if w["eligible"] == "True":
            active.append(100*(x+t)/dt)
            covered &= min(x,t)>0
        else:
            require(w["eligible"]=="False" and begin >= 180*hz, "omitted active ETW second")
    for role, ticks in zip(("xray","tun2socks"),totals):
        actual = sum(float(s["schedule_ms"])*float(s[role+"_sched_pct"])/100000 for s in samples)
        require(near(ticks/hz,actual), "unmatched ETW worker time")
    require(active and covered == ("scheduler_second_coverage" not in failures)
            and (covered and max(active)<50) == ("scheduler_second_cpu" not in failures),
            "unreported ETW second failure")
    return max(active)


def desktops(folder, *, current):
    probes = {}
    seconds = defaultdict(list)
    if current and (folder/"windows-seconds.csv").exists():
        for w in read(folder,"windows-seconds"):
            seconds[w["run"]].append(w)
    if current:
        for probe in read(folder, "windows-sender"):
            require(probe["run"] not in probes and probe["sender"] in ("send-first", "spawn"),
                    "duplicate or unexpected Windows sender")
            probes[probe["run"]] = probe
    waves = defaultdict(list)
    for w in read(folder, "windows-waves"):
        waves[w["run"]].append(w)
    for r, samples in paired(folder, "windows-sustained", "windows-intervals", WINDOWS_KEY):
        s = int(r["duration_s"])
        tcp = waves.pop(r["run"], [])
        scheduler_peak, worker_gaps = windows_coverage(r,samples,tcp)
        short_peak = windows_second_peak(r, samples, seconds.pop(r["run"], []))
        label = r["ip"]+"/"+r["worker"]
        if current:
            probe = probes.pop(r["run"], None)
            require(probe and all(probe[k] == r[k] for k in ("runner","passed","failures"))
                    and int(probe["phase_windows"]) == s//5 and 0 <= int(probe["failed_windows"]) <= s//5
                    and probe["profile"] in (("checkpointabba-ipv6", "portableclient2abba-ipv6") if s == 180
                                              else ("checkpoint60sweep-ipv6", "portable60sweep-ipv6")),
                    "Windows sender identity")
            label += "/" + probe["sender"]
        yield row(r["runner"], r["run"], label, r, s, verified=r["verified"],
                  missing=r["missing"], bad=r["bad"], speed=r["received_mbps"], gap=r["max_verification_gap_ms"],
                  mean=r["mean_cpu_pct"], peak=r["peak_cpu_pct"], memory=r["peak_rss_mib"],
                  windows=[float(w["process_cpu_pct"]) for w in samples], rates=[float(w["mbps"]) for w in samples],
                  scheduler_peak=scheduler_peak, worker_gaps=worker_gaps, short_peak=short_peak,
                  tcp="/".join(w["error"] or w["connections"] for w in tcp))
    require(not waves and not probes and not seconds, "unmatched Windows evidence")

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
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--android-dir", type=Path, help="Additional mixed Android tables")
    source.add_argument("--progress-dir", type=Path, help="Add mixed Android, iPhone, Mac and Windows evidence")
    parser.add_argument("--out", type=Path, help="Index directory, defaults to additional input or folder")
    parser.add_argument("--check", action="store_true", help="verify the index without writing")
    args = parser.parse_args()
    rows = list(collect(args.folder, args.phone, args.android_dir, progress_dir=args.progress_dir))
    dest = (args.out or args.progress_dir or args.android_dir or args.folder) / "udp-trials.csv"
    text = render(rows)
    if args.check:
        require(dest.read_bytes() == text.encode(), "outdated UDP index")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(text.encode())
    print(len(rows), "trials indexed,", sum(r["target_s"] >= 3600 for r in rows), "hour attempts")


if __name__ == "__main__":
    main()
