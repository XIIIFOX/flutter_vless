"""Audit the Wintun phase sender and its independent timer.

Run with OUT RUN:windows-2025:FILE [...] after downloading the raw receipts.
An older run is accepted only with --legacy-run RUN. Preserve failed trials
and every timer overrun. A timestamp marks a Python observation. Overlap with
the independent interpreter is evidence of coincident delay, not causation.
"""
import argparse
from bisect import bisect_right
import json
import math
from pathlib import Path

from report_udp_origin import check, write
import report_udp_sustained as sustained
import runtime_udp_downlink as udp
import runtime_udp_phase as phase

THRESHOLD = udp.PAUSE * 1000
TICK = udp.witness.PERIOD * 1000
EPS = 1e-6  # one nanosecond, to compare millisecond values after subtraction
DETAIL = ("before_send_ms", "send_call_ms", "group_late_ms", "recovery_hold_ms", "readiness_waits")


def numeric(*values):
    return all(type(x) in (float, int) and math.isfinite(x) for x in values)


def count(value):
    return type(value) is int and value >= 0


def validate_timer(u, mode, legacy):
    probe = u.get("sender_probe")
    check(("sender_probe" in u) == ("timer_coverage" in u["checks"]) == (not legacy),
          "unexpected or missing sender probe")
    if legacy:
        return None, []
    check(isinstance(probe, dict) and probe.get("mode") == "send-first" and
          probe.get("timeout_ms") == udp.SEND_TIMEOUT * 1000 and count(probe.get("readiness_waits")),
          "sender policy")
    t = probe["independent_timer"]
    first, last = t["first_ms"], t["last_ms"]
    check(t.get("period_ms") == t.get("minimum_lateness_ms") == TICK
          and numeric(first, last, t["process_cpu_s"]) and t["process_cpu_s"] >= 0 and first < last
          and count(t["ticks"]) and isinstance(t["overruns"], list) and len(t["overruns"]) <= t["ticks"]
          and t.get("covered") is u["checks"]["timer_coverage"], "timer coverage")
    # The receipt does not contain the sender's exact end. Bound it below
    # by the deadline of the final offered group and all observed returns.
    if t["covered"]:
        base = max(0, (u["sent"] - 1) // udp.BURST) * udp.BURST
        check(first <= 0 and last + EPS >= phase.deadline(base, mode) * 1000 and t["ticks"] > 0,
              "timer span")
    overruns = []
    previous = first
    for gap in t["overruns"]:
        a, b = gap["due_ms"], gap["resumed_ms"]
        check(numeric(a, b) and a >= previous + TICK - EPS and b - a >= TICK - EPS
              and b > 0 and b <= last + EPS and a < u["measured_s"] * 1000, "timer overrun")
        overruns.append((a, b))
        previous = b
    if t["covered"]:
        # Every unreported complete tick inside the transfer is <2 periods.
        # Ticks beginning before and ending after the load only increase
        # this conservative upper bound on the time witnessed.
        budget = 2*TICK*(t["ticks"]-len(overruns)) + sum(TICK+b-a for a, b in overruns)
        check(budget + EPS >= phase.deadline(base, mode) * 1000, "timer tick count")
    return t, overruns


def overlaps(intervals):
    """Sum overlap with non-overlapping intervals, without double counting."""
    ends = [b for _, b in intervals]

    def duration(start, end):
        total = 0.
        for i in range(bisect_right(ends, start), len(intervals)):
            a, b = intervals[i]
            if a >= end:
                break
            total += min(b, end) - max(a, start)
        return total if total > EPS else 0.

    return duration


def rows(data, run, runner, *, legacy=False):
    mode = phase.MODES.get(data.get("udp_duration"))
    check(mode in phase.LENGTH, "expected ABBA or SWEEP")
    # Recompute the original delivery, CPU, TCP, phase and build checks
    # before interpreting any timings. A failed gate always stays failed.
    summary, windows, *_ = sustained.tables(data, run, runner)
    u = data["udp"]
    timeline = u["timeline"]
    timer, overruns = validate_timer(u, mode, legacy)
    isolated = "sender_process" in data
    check(isolated == ("isolated_sender" in u["checks"]) == ("spawn" in u.get("sender_probe", {})),
          "isolated sender markers")
    if isolated:
        check(not legacy and data["sender_process"] == "spawn" and mode in phase.LENGTH
              and udp.spawn.valid(data) is u["checks"]["isolated_sender"], "isolated sender receipt")
    check(timeline.get("sender_clock") == "sendto return" and
          isinstance(timeline.get("sender_pauses"), list), "sender pause trace")
    received = timeline["receiver_pauses"]
    same_id = {g["first_id_after_gap"]: g["resumed_ms"] for g in received}
    intervals = [(g["resumed_ms"] - g["gap_ms"], g["resumed_ms"]) for g in received]
    check(all(a[1] <= b[0] + EPS for a,b in zip(intervals, intervals[1:])), "overlapping sink gaps")
    sink = overlaps(intervals)
    delayed = overlaps(overruns)
    common = dict(run=run, runner=runner, profile=data["udp_duration"],
                  sender="timeout-first" if legacy else "spawn" if isolated else "send-first",
                  passed=data["passed"], failures=summary[0]["failures"])
    late = [dict(common, due_ms=a, resumed_ms=b, late_ms=b-a) for a, b in overruns]
    last_id, last_end = -1, 0.
    records = []
    for gap in timeline["sender_pauses"]:
        number, duration, end = (gap[k] for k in ("first_id_after_gap", "gap_ms", "resumed_ms"))
        check(count(number) and last_id < number < u["sent"] and numeric(duration, end)
              and duration >= THRESHOLD and last_end + duration <= end + EPS
              and end <= u["measured_s"] * 1000 + EPS, "sender gap")
        begin = end - duration
        if number == 0:
            check(abs(begin) <= EPS, "first sender gap")
        last_id, last_end = number, end
        check(all((key in gap) != legacy for key in DETAIL), "sender gap fields")
        if not legacy:
            check(numeric(*(gap[key] for key in DETAIL))
                  and all(gap[key] >= 0 for key in DETAIL) and count(gap["readiness_waits"])
                  and abs(gap["before_send_ms"] + gap["send_call_ms"] - duration) <= EPS,
                  "sender gap breakdown")
            target = phase.deadline(number - number % udp.BURST, mode) * 1000
            started = target + gap["recovery_hold_ms"] + gap["group_late_ms"]
            check(started <= end - gap["send_call_ms"] + EPS
                  and (not timer["covered"] or timer["last_ms"] + EPS >= end), "sender group deadline")
        # Assign to the planned phase window by ID. A late send can fall in
        # a different wall-clock CPU window, so keep its actual time too.
        index = number // (phase.BLOCK_SECONDS * phase.RATE)
        bucket = u["phase"]["windows"][index]
        observed = phase.seconds_in_band(bucket)
        records.append(dict(common, planned_window=index+1, arm=bucket["arm"],
                            confirmed=len(bucket["delta_ms"]) == phase.BLOCK_SECONDS and observed >= 4,
                            packet=number, in_group=number % udp.BURST, start_ms=begin, resumed_ms=end,
                            gap_ms=duration, **{k: gap.get(k) for k in DETAIL},
                            sink_overlap_ms=sink(begin, end),
                            timer_overlap_ms=None if legacy else delayed(begin, end),
                            sink_lead_ms=end - same_id[number] if number in same_id else None))
    waits = None if legacy else u["sender_probe"]["readiness_waits"]
    if not legacy:
        check(sum(g["readiness_waits"] for g in records) <= waits, "readiness wait total")
    result = dict(common, phase_windows=len(windows), failed_windows=sum(
        len(w["delta_ms"]) != phase.BLOCK_SECONDS or phase.seconds_in_band(w) < 4
        for w in u["phase"]["windows"]), pauses=len(records),
        mid_group=sum(g["in_group"] != 0 for g in records),
        peak_gap_ms=max((g["gap_ms"] for g in records), default=None),
        with_sink_pause=sum(g["sink_overlap_ms"] > 0 for g in records),
        sink_lead_ge_10_ms=sum((g["sink_lead_ms"] or 0) >= 10 for g in records),
        waits=waits, timer_covered=None if legacy else timer["covered"],
        timer_cpu_s=None if legacy else timer["process_cpu_s"],
        overruns=None if legacy else len(late),
        with_late_timer=None if legacy else sum(g["timer_overlap_ms"] > 0 for g in records))
    return [result], records, late


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="run:runner:receipt.json")
    parser.add_argument("--legacy-run", action="append", default=[])
    args = parser.parse_args()
    outputs = {"sender": [], "sender-pauses": [], "sender-timer": []}
    seen = set()
    for spec in args.inputs:
        run, runner, filename = spec.split(":", 2)
        check(run.isdecimal() and run not in seen and runner in ("windows-2022", "windows-2025"), "run identity")
        seen.add(run)
        data = json.loads(Path(filename).read_bytes())
        for table, records in zip(outputs.values(), rows(data, run, runner, legacy=run in args.legacy_run)):
            table.extend(records)
    check(set(args.legacy_run) <= seen, "unknown legacy run")
    args.out.mkdir(exist_ok=True, parents=True)
    for name, table in outputs.items():
        path = args.out / f"windows-{name}.csv"
        if table:
            write(path, table)
        else:
            path.unlink(missing_ok=True)
    if not all(r["passed"] and r["phase_windows"] == 720 for r in outputs["sender"]):
        raise SystemExit("Measurements exported with failed gates or a pilot duration")


if __name__ == "__main__":
    main()
