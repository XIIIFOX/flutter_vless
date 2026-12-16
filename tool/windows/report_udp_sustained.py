"""Export sanitized sustained UDP tables, preserving all failed gates and tail packets."""
import argparse
import json
import math
from pathlib import Path
import re
import statistics

from report_udp_origin import check, write
import runtime_udp_checkpoint as checkpoint
import runtime_udp_phase as phase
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


def worker_kind(data):
    """Old receipts lack udp_duration. Require all their worker markers to agree."""
    checks = data["udp"]["checks"]
    portable = "portable" in data
    tracing = any(key in data for key in ("checkpoint", "checkpoint_error", "checkpoint_inputs"))
    check(tracing == ("stage_coverage" in checks) and not (portable and tracing), "checkpoint markers")
    check(portable == ("portable_build" in checks) and
          ("receive_buffer" in data) == ("receive_buffer" in checks) == (not portable), "worker markers")
    kind = "checkpoint" if tracing else "portable" if portable else "instrumented"
    if "ring_mode" in data:
        import runtime_udp_ring as ring
        check(kind == "checkpoint" and data["ring_mode"] in ring.MODES and data.get("sender_process") == "spawn"
              and (data.get("udp_duration") == "checkpointabba-ipv6"
                   or data["ring_mode"] == "native" and data.get("udp_duration") == "checkpoint60sweep-ipv6"),
              "unexpected Wintun queue experiment")
    if "udp_duration" in data:
        profile = data["udp_duration"]
        check(isinstance(profile, str) and load.profile(profile) == (data["load_minutes"] * 60, data["transport"]),
              "duration or family mismatch")
        requested = next((name for name in ("portable", "checkpoint") if profile.startswith(name)), "instrumented")
        check(kind == requested, "missing or unexpected worker evidence")
        if profile in load.EOF_CONTROLS:
            key = load.EOF_CONTROLS[profile]
            check(data.get(key) == 2 and data["concurrent"].get("tcp_phases") is True
                  and checks.get("eof_control") is True, "missing EOF control evidence")
            kind = "portable-peer2" if key == "peer_uplink_only_s" else "portable-client2"
    return kind


def verify_checkpoint(data):
    if worker_kind(data) != "checkpoint":
        return None
    u = data["udp"]
    digests = data.get("checkpoint_inputs")
    expected = len(checkpoint.WORKER) + len(checkpoint.NATIVE) + 1
    if "ring_mode" in data:
        expected += 2
    check(data["transport"] == "udp-ipv6" and isinstance(digests, list) and len(digests) == expected
          and all(isinstance(d, str) and re.fullmatch("[0-9a-f]{64}", d) for d in digests)
          and digests == sorted(set(digests)), "checkpoint inputs")
    if "checkpoint_error" in data:
        check("checkpoint" not in data and data["checkpoint_error"] and data["passed"] is False
              and u["checks"]["stage_coverage"] is False, "checkpoint failure marked successful")
        return None
    c = data.get("checkpoint")
    check(isinstance(c, dict), "missing checkpoint")
    pid = data["samples"]["udp"][0]["processes"]["tun2socks"]["pid"]
    raw = {k: v for k, v in c.items() if k not in ("valid", "verified")}
    replay = checkpoint.validate(raw, pid, data)
    check(c.get("valid") is replay["valid"] and c.get("verified") is replay["verified"]
          and u["checks"]["stage_coverage"] is replay["verified"], "checkpoint decision")
    if replay["valid"]:
        # A dropped ID cannot reappear farther along the same ordered path.
        # Each worker stage retains only its first eight ranges.
        prior = []
        for name in checkpoint.STAGES:
            stage = replay[name]
            gaps = stage["first_gaps"]
            for first, last in prior:
                check(any(a <= first <= last <= b for a, b in gaps) or
                      (stage["gaps"] > len(gaps) and first > gaps[-1][1] + 1), "checkpoint gap mismatch")
            prior = gaps
        # A later stage can have eight additional earlier holes, hiding a
        # known gap in its truncated list. Compare every retained gap against
        # the complete receiver bitmap. Reordering affects pause attribution
        # in loss_rows, never the set of IDs that actually arrived.
        for name in checkpoint.STAGES:
            for first, last in replay[name]["first_gaps"]:
                check(any(row["first_id"] <= first <= last <= row["last_id"]
                          for row in u["timeline"]["missing_ranges"]), "missing ID reappeared at receiver")
    return replay


def verify_delivery(data, seconds):
    """Recover the sender, integrity, calibration and progress checks omitted by load.assess."""
    u = data["udp"]
    origin = u["origin"]
    counters = ("sent", "unsent", "planned", "verified", "missing", "duplicates", "reordered", "bad")
    check(all(type(u[k]) is int and u[k] >= 0 for k in counters) and
          all(type(v) is bool for v in u["checks"].values()), "invalid packet counters or gates")
    check(u["measured_s"] >= seconds and math.isfinite(u["measured_s"]) and
          0 <= u["max_verification_gap_ms"] < math.inf, "measurement duration or gap")
    check(data["transport"] in ("udp-ipv4", "udp-ipv6") and origin["key"] == load.udp.ORIGIN_KEY,
          "unexpected Xray counter")
    n = origin["datagrams"]
    if "failed_stage" in origin:
        # A failed StatsService snapshot is terminal for this counter. The
        # independent sender, sink, process clocks and TCP phases remain useful.
        stages = ("before_calibration", "before_load", "after_drain")
        failed = origin["failed_stage"]
        check(failed in stages and n is None and data["passed"] is False
              and u["checks"].get("exact_delivery") is False
              and re.fullmatch(r"[a-zA-Z0-9_]{1,60}", origin.get("error", "")),
              "invalid counter failure")
        prior = stages[:stages.index(failed)]
        check(set(origin) == {"key", "datagrams", "error", "failed_stage", *prior}
              and all(type(origin[k]) is int and origin[k] >= 0 for k in prior), "invalid counter prefix")
    else:
        unit = origin["before_load"] - origin["before_calibration"]
        delta = origin["after_drain"] - origin["before_load"]
        check(type(n) is int and unit in (1280, 1302 if data["transport"] == "udp-ipv6" else 1290)
              and unit == origin["unit_bytes"] and delta == origin["delta_bytes"] == unit * n
              and origin["before_counter_missing"] == u["sent"] - n >= 0
              and origin["after_counter_missing"] == n - u["verified"] >= 0
              and u["missing"] == origin["before_counter_missing"] + origin["after_counter_missing"],
              "Xray calibration")
    expected = dict(
        origin_counter=origin["key"] == load.udp.ORIGIN_KEY and "error" not in origin,
        id_balance=u["missing"] == u["timeline"]["missing_ids"],
        worker_environment=data["gomaxprocs"]["inherited"],
        sender=u["sender_error"] is None and u["sent"] == u["planned"],
        integrity=not any(u[k] for k in ("bad", "duplicates", "reordered", "missing")),
        speed=u["received_mbps"] >= .99 * 4096 * 1280 * 8 / 1e6,
        progress=u["max_verification_gap_ms"] < 1000 and all(w["verified"] > 0 for w in u["windows"]))
    for key, value in expected.items():
        check(u["checks"].get(key) is value, f"inconsistent {key} gate")


def verify_observations(data):
    """Reconcile the independent sender, receiver and elapsed-time records."""
    u = data["udp"]
    samples = data["samples"]["udp"]
    check(samples[0]["sent"] == samples[0]["payload_bytes"] == 0 and
          samples[-1]["sent"] <= u["sent"] and
          (not data["passed"] or samples[-1]["sent"] == u["sent"]), "sampled sender totals")
    # The single sender increments sent after sendto returns. The client can
    # already have verified that one datagram while the sender is preempted.
    # A second such datagram requires the first increment to have happened.
    for sample in samples:
        sent, payload = sample["sent"], sample["payload_bytes"]
        check(type(sent) is int and type(payload) is int and
              0 <= payload <= (sent + 1) * load.udp.SIZE, "sampled receiver ahead of sender")

    pauses = u["timeline"]["receiver_pauses"]
    threshold = load.udp.PAUSE * 1000
    check(u["timeline"]["pause_threshold_ms"] == threshold and isinstance(pauses, list) and
          0 <= u["max_send_gap_ms"] < math.inf, "UDP pause capture")
    last_id, last_time = -1, 0
    for pause in pauses:
        number, gap, resumed = (pause[k] for k in ("first_id_after_gap", "gap_ms", "resumed_ms"))
        check(type(number) is int and 0 <= number < u["sent"] and
              (u["reordered"] or number > last_id) and
              threshold <= gap <= u["max_verification_gap_ms"] and
              gap <= resumed <= u["measured_s"] * 1000 and last_time < resumed,
              "inconsistent UDP receiver pause")
        last_id, last_time = number, resumed

    for wave in data["concurrent"]["waves"]:
        check(0 <= wave["started_s"] <= wave["ended_s"] < math.inf and
              ("error" in wave or wave["started_s"] < wave["ended_s"]), "TCP wave timing")


def verify_cpu(samples, u, valid):
    """Replay the original gates from cumulative samples. Never substitute ETW for a failed process gate."""
    windows, etw = u["windows"], u["schedule"]["windows"]
    cycle_totals = dict.fromkeys(ROLES, 0)
    zeros = {role: [] for role in ROLES}
    checks = dict(cpu_coverage=True, worker_cpu_coverage=True, cycle_coverage=True, qpc_cpu=True,
                  scheduler_coverage=valid, scheduler_cpu=valid)
    if valid:
        # All ETW windows share one QPC frequency, not necessarily 10 MHz.
        ticks = samples[-1]["scheduler_counter"] - samples[0]["scheduler_counter"]
        check(ticks > 0, "scheduler clock")
        # Reconstruct the one integer frequency for archived reports. The
        # live capture uses QueryPerformanceFrequency directly. Per-window
        # values must reproduce both independent CPU slices on this grid.
        frequency = round(1000 * ticks / sum(e["ms"] for e in etw))
        pids = {role: samples[0]["processes"][role]["pid"] for role in ROLES}
        reason = schedule.check_trace(u["schedule"], samples, pids, frequency)
        check(reason is None, f"scheduler timing: {reason}")
        ms_per_tick = 1000 / frequency
        # Both initial markers precede the sender thread. Its first send
        # and the first verified datagram bound the delay from the actual
        # trial epoch to either marker. Later samples cannot start before
        # their absolute deadlines. Use QPC throughout, since the original
        # process denominator can be the coarser GetTickCount64.
        if u["verified"] and not u["missing"] and not u["reordered"]:
            pauses = u["timeline"]["receiver_pauses"]
            first = (pauses[0]["gap_ms"] if pauses and pauses[0]["first_id_after_gap"] == 0
                     else u["timeline"]["pause_threshold_ms"])
            initial_ms = min(first, u["max_send_gap_ms"], u["max_verification_gap_ms"])
            for i, marker in enumerate(samples[1:], 1):
                earliest_ms = i * 5000 - initial_ms
                ticks = marker["scheduler_counter"] - samples[0]["scheduler_counter"]
                check((marker["qpc_s"] - samples[0]["qpc_s"]) * 1000 >= earliest_ms and
                      ticks * 1000 >= frequency * earliest_ms, "early UDP sample boundary")
    # Older receipts predate the optional second grid. If any of the new
    # fields exist, replay both gates and require the complete pilot format.
    if "schedule_seconds" in u or any(k in u["checks"] for k in schedule.second_checks([])):
        check("schedule_seconds" in u and len(samples) == 37, "missing 1 s scheduler metadata")
        rows = (schedule.second_rows(u, samples, frequency)
                if valid and u["schedule_seconds"] is not None else [])
        checks.update(schedule.second_checks(rows))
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
        qpc_ok = min(elapsed) >= 0 and 2 * sum(elapsed) < qpc and w["qpc_cpu_pct"] < 50
        if "qpc_cpu" not in u["checks"]:
            # Before the new gate both clocks were recorded. A failure at
            # another time must not conceal a newly detected breach here.
            check(qpc_ok or w["cpu_pct"] >= 50, "unreported QPC CPU breach")
        checks["qpc_cpu"] &= qpc_ok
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
    if "qpc_cpu" not in u["checks"]:
        del checks["qpc_cpu"]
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
    check(data["gomaxprocs"]["expected"] == "1" and data["gomaxprocs"]["inherited"] is True and
          all(data["gomaxprocs"]["observed_env"][role] == "1" for role in ROLES), "Go settings")
    check(data["cleanup"] == dict(policy_filters=0, workers_remaining=[], capture_routes_and_addresses_clear=True),
          "teardown")
    outer = data["origin_socket"]
    kind = worker_kind(data)
    mode = phase.MODES.get(data.get("udp_duration"))
    check(bool(mode) == ("phase_arm" in data) == ("phase" in u) == ("phase_observed" in u["checks"])
          == ("phase_control" in u["checks"]), "ABBA/SWEEP markers")
    if mode:
        p = u["phase"]
        check(data["phase_arm"] == mode and phase.complete_record(p, u["sent"], mode)
              and p.get("observed") is u["checks"]["phase_observed"] is phase.observed(p, u["sent"], mode),
              f"inconsistent {mode} observation")
    if kind == "checkpoint":
        verify_checkpoint(data)
    if kind in ("portable", "portable-peer2", "portable-client2"):
        import runtime_udp_portable
        check(data["portable"]["tests"] == list(runtime_udp_portable.TESTS) and
              data["portable"]["runtime_socket_readback"] is False, "unverified portable worker")
    else:
        buf = data["receive_buffer"]
        check(buf["pid"] == data["samples"]["udp"][0]["processes"]["tun2socks"]["pid"] and
              buf["status"] == "ok" and 0 < buf["before"] < buf["after"] == buf["requested"] == 524288
              and buf["burst"] == 32 and buf["family"] == int(data["transport"][-1]), "tun2socks admission")
    check(outer["requested"] == 524288 and outer["before"] and outer["after"] and
          outer["xray_readback"] is None, "Xray witness")
    check(u["sent"] + u["unsent"] == u["planned"] == 4096 * seconds and
          u["verified"] + u["missing"] == u["sent"] and
          u["verified"] * 1280 == data["payload_bytes"], "UDP volume")
    check(u["timeline"]["missing_ids"] == u["missing"], "receiver ID balance")
    check(math.isclose(u["received_mbps"], data["payload_bytes"] * 8 / 1e6 / u["measured_s"]), "goodput")
    samples, raw = data["samples"]["udp"], u["windows"]
    check(len(raw) == len(samples) - 1 == seconds // 5, "process coverage")
    verify_delivery(data, seconds)
    verify_observations(data)
    if u["checks"].get("go_coverage"):
        starts = [row["started_s"] for row in concurrent["go"]]
        check(starts == sorted(starts) and all(0 <= start < seconds for start in starts), "Go sample timing")
    check(len({samples[0]["processes"][role]["pid"] for role in ROLES}) == len(ROLES) and
          all(len({s["processes"][role]["pid"] for s in samples}) == 1 for role in ROLES), "worker identity")
    check(sum(w["verified"] for w in raw) == u["cycles"]["sampled_packets"] <= u["verified"], "sampled packets")
    scheduled = u["schedule"]
    valid = schedule.validate(scheduled, seconds=seconds)
    verify_cpu(samples, u, valid)
    check(data["passed"] is all(u["checks"].values()), "original decision")
    checks = dict(u["checks"])
    replay = dict(data, udp=dict(u, checks=checks))
    decision = load.assess(replay, seconds)
    if "qpc_cpu" not in u["checks"]:
        # verify_cpu has independently checked this clock. Preserve the
        # original archived gate names and the original pass/fail decision.
        checks.pop("qpc_cpu")
    check(decision == data["passed"] and checks == u["checks"], "recomputed gates")
    common = dict(run=run, runner=runner, ip=data["transport"], duration_s=seconds,
                  worker=kind + ("-" + mode.lower() if mode else "")
                  + ("-ring-" + data["ring_mode"] if "ring_mode" in data else ""))
    if "reader_probe" in data:
        common["worker"] += "-reader" + str(data["reader_probe"]["capacity_mib"])
    if "queue_sink_mib" in data:
        import runtime_udp_reader_probe as reader
        check(reader.valid_queue_sink(data), "queue sink control")
        common["worker"] += "-sink8"
    windows = []
    for i, (a, b, w) in enumerate(zip(samples, samples[1:], raw)):
        dt = b["seconds"] - a["seconds"]
        check(w["sent"] == b["sent"] - a["sent"] >= 0 and
              w["verified"]*1280 == b["payload_bytes"] - a["payload_bytes"] >= 0, "sampled delivery")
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
    summary.update(missing_before_counter=u["origin"].get("before_counter_missing"),
                   missing_after_counter=u["origin"].get("after_counter_missing"),
                   counter_failed_stage=u["origin"].get("failed_stage"),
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
        times = sorted(r["duration_ms"] for r in wave.get("flows", [])
                       if "error" not in r and r.get("origin_receipts",1)==1)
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
    c = verify_checkpoint(data)
    if c is None:
        return []
    u = data["udp"]
    rows = []
    for name in checkpoint.STAGES:
        stage = c[name]
        row = dict(run=run,runner=runner,seconds=data["load_minutes"]*60,stage=name,
                   sent=u["sent"],xray_outbound=u["origin"]["datagrams"],sink=u["verified"])
        for key in ("valid","verified","ring_overflow","bad_checksum","write_errors","tun_errors"):
            row[key]=c[key]
        for key in ("challenge","calibrated","count","missing","gaps","order_errors","bad"):
            row[key]=stage[key]
        row["first_gaps"]=json.dumps(stage["first_gaps"],separators=(',',':'))
        rows.append(row)
    return rows


def ring_rows(data, run, runner):
    import runtime_udp_ring as ring
    if "ring_mode" not in data:
        return []
    c = verify_checkpoint(data)
    if c is None:
        return []
    r = c["ring"]
    return [dict(run=run, runner=runner, mode=r["mode"], seconds=data["load_minutes"]*60,
                 valid=c["valid"], verified=c["verified"], pulses=r["pulses"],
                 pressure_complete=None if r["mode"] == "native" else ring.complete_pressure(r),
                 injected=r["injected"], actual=r["actual"], lost_at_ring=c["ring_overflow"],
                 **{f"recovery_{i}_us": us for i, us in enumerate(r["recovery_us"], 1)}, **r["queue"])]


def phase_rows(data, run, runner):
    """Emit every timed exchange, including the failing attempt and later tasks."""
    load_data = data["concurrent"]
    waves = load_data["waves"]
    if not load_data.get("tcp_phases"):
        check(not any("steps_ms" in f for w in waves for f in w.get("flows", [])), "phase marker")
        return []
    phases = load.churn.PHASES
    result, known = [], {}
    for number, wave in enumerate(waves, 1):
        flows = wave.get("flows")
        if not flows:
            check("error" in wave and not data["passed"], "TCP wave missing")
            continue
        check(len(flows) == load.churn.SECONDS * load.churn.RATE, "missing TCP task")
        complete = []
        lags = []
        for i, flow in enumerate(flows):
            stage = flow.get("failed_step")
            check(flow["id"] == f"series-{number}-{i}" and
                  ((stage is None and "error" not in flow) or (stage in phases and
                   re.fullmatch(r"[a-zA-Z0-9_]{1,60}",flow["error"]))), "invalid TCP stage")
            keys = phases if stage is None else phases[:phases.index(stage)+1]
            steps = flow["steps_ms"]
            check(set(keys)==set(steps) and all(math.isfinite(x) and x>=0 for x in steps.values()) and
                  math.isclose(sum(steps.values()),flow["elapsed_ms"],abs_tol=.000001), "invalid phase clocks")
            receipts = flow["origin_receipts"]
            check(type(receipts) is int and receipts>=0, "origin receipt count")
            if receipts:
                check(0<=flow["origin_read_ms"]<=flow["origin_write_ms"], "invalid server clock")
            else:
                check("origin_read_ms" not in flow and "origin_write_ms" not in flow, "unexpected origin marks")
            idx = flow.get("tuple_index")
            check((idx is None and stage=="connect") or
                  (type(idx) is int and 0<idx<=len(known)+1 and stage!="connect"), "invalid connection index")
            previous = known.get(idx)
            if idx is not None:
                known[idx] = (number,i)
            if stage is None and receipts==1:
                complete.append(flow["duration_ms"])
            lags.append(flow["start_lag_ms"])
            row = dict(run=run,runner=runner,udp=data["transport"],peer_uplink_only_s=data.get("peer_uplink_only_s"),
                       client_uplink_only_s=data.get("client_uplink_only_s"), wave=number,attempt=i,
                       tuple_index=idx,previous_wave=previous[0] if previous else None,
                       previous_attempt=previous[1] if previous else None)
            for field in ("start_lag_ms","elapsed_ms","duration_ms","origin_receipts","origin_read_ms",
                          "origin_write_ms","failed_step","error","errno","winerror"):
                row[field] = flow.get(field)
            row.update({name+"_ms":steps.get(name) for name in phases})
            result.append(row)
        check(wave["connections"]==len(complete) and wave["upload_bytes"]==len(complete)*load.churn.REQUEST_BYTES
              and wave["download_bytes"]==len(complete)*load.churn.RESPONSE_BYTES and
              wave["start_lag_max_ms"]==max(lags) and
              wave["median_lifetime_ms"]==(statistics.median(complete) if complete else None),
              "invalid TCP totals")
        failed = (len(complete)<len(flows) or max(lags)>=750 or sorted(lags)[int(.95*len(lags))-1]>=250)
        check(("error" in wave)==failed and (not failed or not data["passed"]), "unreported TCP failure")
    return result


def arm_summary(rows):
    """Weight by the measured duration on each clock. Never impute absent ETW."""
    valid = all(r["schedule_ms"] is not None for r in rows)
    n = sum(r["verified"] for r in rows)
    elapsed = sum(r["seconds"] for r in rows)
    scheduled = sum(r["schedule_ms"] for r in rows) if valid else 0
    return dict(confirmed=sum(r["confirmed"] for r in rows),
                sent=sum(r["sent"] for r in rows), verified=n,
                other_arm_sent=sum(r["other_arm_sent"] for r in rows),
                tcp_ms=sum(r["tcp_ms"] for r in rows),
                process_mean=sum(r["process_cpu_pct"] * r["seconds"] for r in rows) / elapsed,
                process_peak=max(r["process_cpu_pct"] for r in rows),
                process_ge50=sum(r["process_cpu_pct"] >= 50 for r in rows),
                zero_windows=sum(r["any_zero_ticks"] for r in rows),
                schedule_mean=(sum(r["schedule_cpu_pct"] * r["schedule_ms"] for r in rows)
                               / scheduled if valid else None),
                schedule_peak=max(r["schedule_cpu_pct"] for r in rows) if valid else None,
                schedule_ge50=sum(r["schedule_cpu_pct"] >= 50 for r in rows) if valid else None,
                mean_abs_gap_pp=sum(r["abs_gap_pp"] * r["seconds"] for r in rows) / elapsed if valid else None,
                cycles_per_verified=sum(r["cycles"] for r in rows) / n if n else None)


def abba_rows(data, windows, *, sweep=False):
    """Pair all four adjacent windows, including mixed or failed measurements."""
    if data.get("udp_duration") not in (phase.SWEEP_PROFILES if sweep else phase.ABBA_PROFILES):
        return [], []
    u = data["udp"]
    samples = data["samples"]["udp"]
    waves = data["concurrent"]["waves"]
    rows, pairs = [], []
    size = phase.BLOCK_SECONDS * phase.RATE
    # All three designated IDs are on arm A. Keep every observed interval
    # but never present an injected stall as an A/B estimate of sender cost.
    injected = data.get("ring_mode") in ("drop", "queue")
    paused = "reader_probe" in data
    for i, (w, p, raw) in enumerate(zip(windows, u["phase"]["windows"], u["windows"])):
        # A late sample or a catch-up burst can mix two arms. Count actual
        # sender IDs crossing the requested arm, separately from delivery.
        first, end = samples[i]["sent"], samples[i+1]["sent"]
        mixed = 0 if sweep else sum(max(0, min(end, (j+1)*size) - max(first, j*size))
                    for j in range(len(windows)) if phase.ABBA[j % 4] != p["arm"])
        overlap = sum(max(0, min(w["end_s"], t["ended_s"]) - max(w["start_s"], t["started_s"]))
                      for t in waves)
        etw = w["schedule_cpu_pct"]
        gap = w["process_cpu_pct"] - etw if etw is not None else None
        cycles = sum(w[k + "_cycles"] for k in ROLES)
        good = phase.seconds_in_band(p)
        row = dict(w, trial_passed=data["passed"], phase_control=u["checks"]["phase_control"],
                   block=i//4+1, window=i+1, phase=p["arm"], groups=p["groups"],
                   confirmed=good >= 4 and len(p["delta_ms"]) == phase.BLOCK_SECONDS,
                   seconds_in_band=good, return_concentration=p["concentration"],
                   delta_ms=statistics.median(p["delta_ms"]) if p["delta_ms"] else None,
                   other_arm_sent=mixed, start_packet_drift=first-i*size, end_packet_drift=end-(i+1)*size,
                   tcp_ms=overlap*1000, qpc_process_pct=raw["qpc_cpu_pct"],
                   gap_pp=gap, abs_gap_pp=abs(gap) if gap is not None else None,
                   any_zero_ticks=any(w[k + "_zero_ticks"] for k in ROLES),
                   cycles=cycles, cycles_per_verified=cycles/w["verified"] if w["verified"] else None)
        for j in range(phase.BLOCK_SECONDS):
            row[f"second_{j+1}_ms"] = p["delta_ms"][j] if j < len(p["delta_ms"]) else None
        if not sweep:
            row.update(refusal_experiment=injected, reader_experiment=paused, trigger_ids_sent=sum(
                first <= second*phase.RATE < end for second in (15, 40, 120)) if injected else 0)
        if sweep:
            del row["block"], row["other_arm_sent"]
            row.update(target_ms=phase.NOMINAL_DELTA_MS, tolerance_ms=phase.TOLERANCE_MS)
        rows.append(row)
        if not sweep and i % 4 == 3:
            block = rows[-4:]
            pair = {k: row[k] for k in ("run", "runner", "ip", "worker", "trial_passed", "phase_control", "block")}
            pair.update(start_s=block[0]["start_s"], end_s=w["end_s"], tcp=any(r["wave"] for r in block))
            pair.update(refusal_experiment=injected, reader_experiment=paused,
                        trigger_ids_sent=sum(r["trigger_ids_sent"] for r in block))
            a, b = [arm_summary([r for r in block if r["phase"] == arm]) for arm in "AB"]
            for key, x in a.items():
                y = b[key]
                pair["a_" + key], pair["b_" + key] = x, y
                pair["b_minus_a_" + key] = y - x if not (injected or paused) and x is not None and y is not None else None
            pairs.append(pair)
    return rows, pairs


def main():
    import runtime_udp_reader_probe as reader
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="run:runner:receipt.json")
    args = parser.parse_args()
    names = ("sustained", "intervals", "go", "waves", "losses", "checkpoints", "tcp-phases", "abba", "abba-pairs",
             "sweep", "ring", "reader-pulses")
    outputs = [[] for _ in names]
    for spec in args.inputs:
        run, runner, path = spec.split(":", 2)
        check(run.isdecimal() and runner in ("windows-2022", "windows-2025"), "run identity")
        check(not any(r["run"] == run for r in outputs[0]), "duplicate run")
        data = json.loads(Path(path).read_bytes())
        base = tables(data,run,runner)
        for group, rows in zip(outputs, (*base,loss_rows(data,run,runner),
                                        checkpoint_rows(data,run,runner),phase_rows(data,run,runner),
                                        *abba_rows(data,base[1]),abba_rows(data,base[1],sweep=True)[0],
                                        ring_rows(data,run,runner), reader.rows(data,run,runner))):
            group.extend(rows)
    args.out.mkdir(exist_ok=True, parents=True)
    for kind, rows in zip(names, outputs):
        path = args.out / f"windows-{kind}.csv"
        if rows:
            write(path, rows)
        elif kind in ("losses", "checkpoints", "tcp-phases", "abba", "abba-pairs", "sweep", "ring", "reader-pulses"):
            # A new successful export into the same directory must not inherit
            # another run's optional losses or instrumentation.
            path.unlink(missing_ok=True)
    if not all(row["passed"] and row["duration_s"] == 3600 for row in outputs[0]):
        raise SystemExit("Measurements exported with failed gates or a pilot duration")


if __name__ == "__main__":
    main()
