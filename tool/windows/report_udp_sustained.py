"""Export sanitized sustained UDP tables, preserving all failed gates and tail packets."""
import argparse
import json
import math
from pathlib import Path
import statistics

from report_udp_origin import check, write
import runtime_udp_schedule as schedule
import runtime_udp_sustained as load
import runtime_udp_worker_ab as ab

MIB = 1024 ** 2
ROLES = ("xray", "tun2socks")


def totals(sample):
    result = {}
    for field in ("rss_bytes", "private_bytes", "handles", "threads"):
        total = sum(sample["processes"][role][field] for role in ROLES)
        if field.endswith("_bytes"):
            result[field[:-6] + "_mib"] = total / MIB
        else:
            result[field] = total
    return result


def near_wave(a, b, waves):
    return next((i for i, w in enumerate(waves, 1)
                 if w["started_s"] < b and w["ended_s"] > a), 0)


def verify_cpu(samples, u, valid):
    """Replay the original gates from cumulative samples. Never substitute ETW for a failed process gate."""
    windows, etw = u["windows"], u["schedule"]["windows"]
    cycle_totals = dict.fromkeys(ROLES, 0)
    zeros = {role: [] for role in ROLES}
    checks = dict(cpu_coverage=True, worker_cpu_coverage=True, cycle_coverage=True,
                  scheduler_coverage=valid, scheduler_cpu=valid)
    if valid:
        # All ETW windows share one QPC frequency, not necessarily 10 MHz.
        ticks = samples[-1]["scheduler_counter"] - samples[0]["scheduler_counter"]
        check(ticks > 0, "scheduler clock")
        ms_per_tick = sum(e["ms"] for e in etw) / ticks
    for i, (a, b, w) in enumerate(zip(samples, samples[1:], windows)):
        dt, qpc = b["seconds"] - a["seconds"], b["qpc_s"] - a["qpc_s"]
        check(dt == w["seconds"] > 0 and b["seconds"] == w["end_s"] and
              qpc == w["qpc_seconds"] > 0, "window time")
        elapsed = []
        for role in ROLES:
            before, after = a["processes"][role], b["processes"][role]
            worker = w["workers"][role]
            for sample in (before, after):
                check(sample["cpu_seconds"] == sample["user_seconds"] + sample["kernel_seconds"]
                      and type(sample["cycles"]) is int, "process counters")
            delta = {key: after[key] - before[key] for key in ("cpu_seconds", "user_seconds", "kernel_seconds", "cycles")}
            check(delta.items() <= worker.items(), f"{role} counter deltas")
            cpu, cycles = delta["cpu_seconds"], delta["cycles"]
            check(math.isfinite(cpu) and worker["qpc_cpu_pct"] == cpu * 100 / qpc, "worker QPC CPU")
            elapsed.append(cpu)
            cycle_totals[role] += cycles
            zero = cpu == 0 and cycles > 0
            check(worker["zero_ticks_with_cycles"] is zero, "zero tick marker")
            if zero:
                zeros[role].append(b["seconds"])
            checks["worker_cpu_coverage"] &= cpu > 0
            checks["cycle_coverage"] &= cycles > 0
        covered = min(elapsed) >= 0 and (not w["verified"] or sum(elapsed) > 0)
        check(w["cpu_covered"] is covered and w["cpu_pct"] == sum(elapsed) * 100 / dt
              and w["qpc_cpu_pct"] == sum(t * 100 / qpc for t in elapsed), "process CPU window")
        checks["cpu_coverage"] &= covered
        if valid:
            e = etw[i]
            ms = (b["scheduler_counter"] - a["scheduler_counter"]) * ms_per_tick
            # The ETW marker is captured between the two clock reads of each sample.
            check(math.isclose(e["ms"], ms, rel_tol=1e-12) and
                  -a["sample_ms"] - .001 <= ms - qpc * 1000 <= b["sample_ms"] + .001,
                  "scheduler sample boundaries")
            checks["scheduler_cpu"] &= e["cpu_pct"] < 50 and (e["xray_ms"] + e["tun2socks_ms"]) * 2 < e["ms"]
    peak = max(windows, key=lambda w: w["cpu_pct"])
    duration = samples[-1]["seconds"] - samples[0]["seconds"]
    mean = sum(w["cpu_pct"] * w["seconds"] for w in windows) / duration
    check(u["peak_cpu_pct"] == peak["cpu_pct"] and math.isclose(u["mean_cpu_pct"], mean, rel_tol=1e-12),
          "process CPU summary")
    checks["cpu"] = peak["cpu_pct"] < 50
    check(u["cycles"]["total"] == cycle_totals and u["cycles"]["zero_tick_windows"] == zeros, "cycle summary")
    diag = u["cpu_diagnostics"]
    check(diag["peak_end_s"] == peak["end_s"] and diag["peak_workers"] == peak["workers"] and
          diag["qpc_peak_pct"] == max(w["qpc_cpu_pct"] for w in windows) and
          diag["intervals_at_or_above_50"] == sum(w["cpu_pct"] >= 50 for w in windows) and
          diag["incomplete_windows"] == sum(any(w["workers"][r]["cpu_seconds"] <= 0 for r in ROLES)
                                            for w in windows), "CPU diagnostics")
    for key, expected in checks.items():
        check(u["checks"].get(key) is expected, f"inconsistent {key} gate")


def tables(data, run, runner):
    u = data["udp"]
    concurrent = data["concurrent"]
    seconds = data["load_minutes"] * 60
    check(seconds in load.WAVES and data["arm"] == "B" and concurrent["transport"] == load.TCP, "unexpected profile")
    check(ab.PINNED.items() <= data["hashes"].items(), "input hash")
    check(data["gomaxprocs"]["expected"] == "1" and data["gomaxprocs"]["inherited"], "Go settings")
    check(data["cleanup"] == dict(policy_filters=0, workers_remaining=[], capture_routes_and_addresses_clear=True),
          "teardown")
    outer = data["origin_socket"]
    if data.get("portable"):
        import runtime_udp_portable
        check(data["portable"]["tests"] == list(runtime_udp_portable.TESTS) and
              data["portable"]["runtime_socket_readback"] is False, "unverified portable worker")
    else:
        buf = data["receive_buffer"]
        check(buf["status"] == "ok" and 0 < buf["before"] < buf["after"] == buf["requested"] == 524288
              and buf["burst"] == 32 and buf["family"] == int(data["transport"][-1]), "tun2socks admission")
    check(outer["requested"] == 524288 and outer["before"] and outer["after"] and
          outer["xray_readback"] is None, "Xray witness")
    check(u["sent"] + u["unsent"] == u["planned"] == 4096 * seconds and
          u["verified"] + u["missing"] == u["sent"] and
          u["verified"] * 1280 == data["payload_bytes"], "UDP volume")
    check(u["timeline"]["missing_ids"] == u["missing"] == u["origin"]["before_counter_missing"] +
          u["origin"]["after_counter_missing"], "Xray counter balance")
    check(math.isclose(u["received_mbps"], data["payload_bytes"] * 8 / 1e6 / u["measured_s"]), "goodput")
    samples, raw = data["samples"]["udp"], u["windows"]
    check(len(raw) == len(samples) - 1 == seconds // 5, "process coverage")
    check(len({samples[0]["processes"][role]["pid"] for role in ROLES}) == len(ROLES) and
          all(len({s["processes"][role]["pid"] for s in samples}) == 1 for role in ROLES), "worker identity")
    check(sum(w["verified"] for w in raw) == u["cycles"]["sampled_packets"] <= u["verified"], "sampled packets")
    scheduled = u["schedule"]
    valid = schedule.validate(scheduled, seconds=seconds)
    verify_cpu(samples, u, valid)
    check(data["passed"] is all(u["checks"].values()), "original decision")
    checks = dict(u["checks"])
    replay = dict(data, udp=dict(u, checks=checks))
    check(load.assess(replay, seconds) == data["passed"] and checks == u["checks"], "recomputed gates")
    common = dict(run=run, runner=runner, ip=data["transport"], duration_s=seconds,
                  worker="portable" if data.get("portable") else
                         "checkpoint" if data.get("checkpoint_inputs") else "instrumented")
    windows = []
    for i, (a, b, w) in enumerate(zip(samples, samples[1:], raw)):
        dt = b["seconds"] - a["seconds"]
        check(w["verified"]*1280 == b["payload_bytes"] - a["payload_bytes"], "sampled delivery")
        row = dict(common, start_s=a["seconds"], end_s=b["seconds"], seconds=dt,
                   wave=near_wave(a["seconds"], b["seconds"], concurrent["waves"]),
                   sent=w["sent"], verified=w["verified"], mbps=w["verified"]*1280*8/1e6/dt,
                   process_cpu_pct=w["cpu_pct"], process_coverage=w["cpu_covered"], **totals(b))
        e = scheduled["windows"][i] if valid else {}
        row.update(schedule_ms=e.get("ms"), schedule_cpu_pct=e.get("cpu_pct"))
        for role in ROLES:
            worker = w["workers"][role]
            row[role + "_cpu_pct"] = worker["cpu_seconds"] * 100 / dt
            row[role + "_sched_pct"] = e[role + "_ms"]*100/e["ms"] if valid else None
            row[role + "_cycles"] = worker["cycles"]
            row[role + "_zero_ticks"] = worker["zero_ticks_with_cycles"]
            row[role + "_rss_mib"] = b["processes"][role]["rss_bytes"] / MIB
            row[role + "_private_mib"] = b["processes"][role]["private_bytes"] / MIB
        windows.append(row)
    summary = dict(common, head=data["head"], tun_sha256=data["tun_sha256"], passed=data["passed"],
                   failures=" ".join(sorted(k for k, v in checks.items() if not v)))
    summary.update({k: u[k] for k in ("sent", "verified", "missing", "unsent", "duplicates", "reordered",
                   "bad", "received_mbps", "max_send_gap_ms", "max_verification_gap_ms", "first_in_group_p99_ms",
                   "mean_cpu_pct", "peak_cpu_pct")})
    summary.update(missing_before_counter=u["origin"]["before_counter_missing"],
                   missing_after_counter=u["origin"]["after_counter_missing"],
                   after_last_sample=u["verified"]-u["cycles"]["sampled_packets"],
                   raw_ge50=sum(w["cpu_pct"] >= 50 for w in raw),
                   etw_valid=valid, etw_reason=scheduled.get("reason"), etw_events_lost=scheduled.get("lost_events"))
    for name in ("mean", "peak", "ge50", "wave_peak", "steady_peak"):
        summary["etw_" + name] = None
    if valid:
        time_ms = sum(w["schedule_ms"] for w in windows)
        summary.update(etw_mean=sum(w["schedule_cpu_pct"]*w["schedule_ms"] for w in windows)/time_ms,
                       etw_peak=max(w["schedule_cpu_pct"] for w in windows),
                       etw_ge50=sum(w["schedule_cpu_pct"] >= 50 for w in windows))
        for name, during in (("wave", True), ("steady", False)):
            summary[f"etw_{name}_peak"] = max((w["schedule_cpu_pct"] for w in windows
                                                if bool(w["wave"]) == during), default=None)
    for field in ("rss_mib", "private_mib", "handles", "threads"):
        summary["initial_" + field] = totals(samples[0])[field]
        summary["warm_" + field] = statistics.median(w[field] for w in windows[12:24])
        summary["late_" + field] = statistics.median(w[field] for w in windows[-12:])
        summary["peak_" + field] = max(totals(s)[field] for s in samples)
        summary["idle_" + field] = totals(data["samples"]["post_load_idle"][-1])[field]
    go, waves = [], []
    for label, obs in ([("before", concurrent["before"])] + [("load", r) for r in concurrent["go"]]
                       + [("after", concurrent["after"]), ("idle", concurrent["idle"])]):
        row = dict(common, stage=label, offset=obs.get("offset"), seconds=obs.get("started_s"))
        for key in ("alloc", "sys", "totalalloc", "numgc", "pausetotalns", "liveobjects", "numgoroutine", "error"):
            row[key] = obs.get(key)
        go.append(row)
    for i, wave in enumerate(concurrent["waves"], 1):
        times = sorted(r["duration_ms"] for r in wave.get("flows", []))
        row = dict(common, wave=i)
        for key in ("offset", "started_s", "ended_s", "connections", "upload_bytes", "download_bytes",
                    "median_lifetime_ms", "start_lag_max_ms", "error"):
            row[key] = wave.get(key)
        row["p95_ms"] = times[math.ceil(.95 * len(times))-1] if times else None
        row["worst_ms"] = max(times, default=None)
        waves.append(row)
    return [summary], windows, go, waves


def loss_rows(data, run, runner):
    u = data['udp']
    timeline = u['timeline']
    pauses = {v['first_id_after_gap']: v for v in timeline['receiver_pauses']}
    rows = []
    prior_id = -2
    for gap in timeline['missing_ranges']:
        first, last = gap['first_id'], gap['last_id']
        check(prior_id+1<first<=last<u['sent'] and 0<=gap['first_send_ms']<=gap['last_send_ms'],
              'invalid missing range')
        prior_id = last
        # The receiver logs pauses >=10 ms. With reordering the next numeric
        # ID need not be the packet that arrived after a receive pause.
        pause = {} if u['reordered'] else pauses.get(last+1,{})
        row = dict(run=run,runner=runner,ip=data['transport'],first_id=first,last_id=last,
                   missing=last-first+1,missing_bytes=1280*(last-first+1),
                   receive_gap_ms=pause.get('gap_ms'),resumed_ms=pause.get('resumed_ms'))
        for key in ('first_send_ms','last_send_ms','prior_pause_ms','since_resume_ms'):
            row[key] = gap[key]
        rows.append(row)
    check(sum(r['missing'] for r in rows)==timeline['missing_ids']==u['missing'], 'loss total')
    return rows


def checkpoint_rows(data, run, runner):
    if not data.get("checkpoint_inputs"):
        return []
    c = data["checkpoint"]
    u = data["udp"]
    check(data["transport"]=="udp-ipv6" and not data.get("portable") and
          c["pid"]==data["samples"]["udp"][0]["processes"]["tun2socks"]["pid"], "checkpoint identity")
    rows = []
    for name in ("read","written","tun"):
        stage = c[name]
        check(type(stage["count"]) is int and type(stage["missing"]) is int and
              len(stage["first_gaps"])==min(stage["gaps"],8), "checkpoint structure")
        if c["valid"]:
            check(stage["count"]+stage["missing"]==u["sent"] and
                  stage["challenge"] and stage["calibrated"] and not stage["order_errors"] and
                  not stage["bad"], "checkpoint balance")
        if c["verified"]:
            check(c["valid"] and stage["count"]==u["sent"] and
                  all(c[k]==0 for k in ("ring_overflow","bad_checksum","write_errors","tun_errors")),
                  "checkpoint delivery")
        row = dict(run=run,runner=runner,seconds=data["load_minutes"]*60,stage=name,
                   sent=u["sent"],xray_outbound=u["origin"]["datagrams"],sink=u["verified"])
        for key in ("valid","verified","ring_overflow","bad_checksum","write_errors","tun_errors"):
            row[key]=c[key]
        for key in ("challenge","calibrated","count","missing","gaps","order_errors","bad"):
            row[key]=stage[key]
        row["first_gaps"]=json.dumps(stage["first_gaps"],separators=(',',':'))
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="run:runner:receipt.json")
    args = parser.parse_args()
    outputs = [[], [], [], [], [], []]
    for spec in args.inputs:
        run, runner, path = spec.split(":", 2)
        check(run.isdecimal() and runner in ("windows-2022", "windows-2025"), "run identity")
        check(not any(r["run"] == run for r in outputs[0]), "duplicate run")
        data = json.loads(Path(path).read_bytes())
        for group, rows in zip(outputs, (*tables(data,run,runner),loss_rows(data,run,runner),
                                        checkpoint_rows(data,run,runner))):
            group.extend(rows)
    args.out.mkdir(exist_ok=True, parents=True)
    for kind, rows in zip(("sustained", "intervals", "go", "waves", "losses", "checkpoints"), outputs):
        if rows:
            write(args.out / f"windows-{kind}.csv", rows)
    if not all(row["passed"] and row["duration_s"] == 3600 for row in outputs[0]):
        raise SystemExit("Measurements exported with failed gates or a pilot duration")


if __name__ == "__main__":
    main()
