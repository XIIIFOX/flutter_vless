"""Reconcile Wintun reader lag and missing IDs on the ABBA/SWEEP clocks.

The estimate counts earlier, eventually received IDs still unverified at
the first missing sendto return. That includes in-flight work anywhere on
the path. It is not a kernel queue measurement. Range sizes are attributed
by their first send only. The reader logs pauses of at least 10 ms, so a
blank estimate means no usable overlap, never zero outstanding packets.
Pulse and outside columns refer only to scheduled ring pressure. The
separate receiver experiment is marked by reader_probe_mib.
"""
import argparse
from bisect import bisect_left, bisect_right
import json
from pathlib import Path

from report_udp_origin import check, write
import report_udp_sender as sender
import report_udp_sustained as report
import runtime_udp_downlink as udp
import runtime_udp_phase as phase


PULSE_SECONDS = (15, 40, 120)
GUARD_MS = 600  # descriptive ±0.6 s band around each scheduled 376 ms pulse
MIB = 2**20
EPS = sender.EPS


def deadline_ms(number, mode):
    return phase.deadline(number - number % udp.BURST, mode) * 1000


def capacity_bytes(data):
    size = data.get("client_receive_capacity")
    if "queue_sink_mib" in data:
        import runtime_udp_reader_probe as reader
        check(reader.valid_queue_sink(data), "queue sink control")
        return size
    probe = data.get("reader_probe", {})
    check(isinstance(probe, dict), "reader marker")
    requested = probe.get("capacity_mib") if "reader_probe" in data else 2
    check(type(requested) is int and requested in (2, 8) and type(size) is int
          and size == requested*MIB, "reader receive capacity")
    return size


def missing_prefix(u, mode):
    """Validate inclusive, maximal missing runs before doing any rank arithmetic."""
    ranges = u["timeline"]["missing_ranges"]
    check(isinstance(ranges, list), "missing ranges")
    gaps = u["timeline"]["sender_pauses"]
    gap_ids = [g["first_id_after_gap"] for g in gaps]
    ends, prefix = [], [0]
    previous = 0.
    for row in ranges:
        first, last = row["first_id"], row["last_id"]
        check(sender.count(first) and sender.count(last) and first <= last < u["sent"]
              and (not ends or first > ends[-1] + 1), "missing ID order")
        for number, key in ((first, "first_send_ms"), (last, "last_send_ms")):
            stamp = row.get(key)
            if stamp is None:
                continue
            check(sender.numeric(stamp) and previous <= stamp <= u["measured_s"]*1000 + EPS
                  and stamp + EPS >= deadline_ms(number, mode), "missing send clock")
            # A captured sender pause also timestamps the immediately
            # preceding ID. Both ends must agree with the loss receipt.
            i = bisect_right(gap_ids, number)
            if i:
                delta = stamp - gaps[i-1]["resumed_ms"]
                check(delta >= -EPS and (number != gap_ids[i-1] or abs(delta) <= EPS),
                      "missing send before resume")
            if i < len(gaps):
                delta = gaps[i]["resumed_ms"] - gaps[i]["gap_ms"] - stamp
                check(delta >= -EPS and (number + 1 != gap_ids[i] or abs(delta) <= EPS),
                      "missing send after pause start")
            previous = stamp
        if first == last and None not in (row.get("first_send_ms"), row.get("last_send_ms")):
            check(row["first_send_ms"] == row["last_send_ms"], "single send clock")
        ends.append(last)
        prefix.append(prefix[-1] + last - first + 1)
    check(prefix[-1] == u["missing"] == u["timeline"]["missing_ids"], "missing ID total")
    return ends, prefix


def rows(data, run, runner):
    # Replay every existing gate first. The reader view cannot rehabilitate
    # a failed clock, missing worker sample or failed concurrent TCP exchange.
    original, _, _ = sender.rows(data, run, runner)
    tcp = report.phase_rows(data, run, runner)
    capacity = capacity_bytes(data)
    mode = phase.MODES[data["udp_duration"]]
    u = data["udp"]
    timeline = u["timeline"]
    ranges = timeline["missing_ranges"]
    ends, prefix = missing_prefix(u, mode)
    pauses = timeline["receiver_pauses"]
    times = [p["resumed_ms"] for p in pauses]
    ordered = not (u["reordered"] or u["duplicates"] or u["bad"])
    checkpoint = data.get("checkpoint", {})
    ring = checkpoint.get("ring", {})
    q = ring.get("queue", {})
    pressures = data.get("ring_mode") in ("drop", "queue")
    pulses = PULSE_SECONDS[:ring.get("pulses", 0)] if pressures else ()

    def near_pulse(time_ms):
        return any(abs(time_ms - s*1000) < GUARD_MS for s in pulses)

    lags, outside = [], []
    for p in pauses:
        number, end = p["first_id_after_gap"], p["resumed_ms"]
        idx = bisect_left(ends, number)
        check(idx == len(ranges) or number < ranges[idx]["first_id"], "missing receiver pause ID")
        if ordered:
            previous = number - 1
            if idx and previous == ends[idx-1]:
                previous = ranges[idx-1]["first_id"] - 1
            begin = end - p["gap_ms"]
            check(abs(begin) <= EPS if previous < 0 else begin + EPS >= deadline_ms(previous, mode),
                  "receiver gap starts before prior packet")
        lag = end - deadline_ms(number, mode)
        check(lag >= -EPS, "receiver ahead of group deadline")
        lags.append(lag)
        if not near_pulse(end):
            outside.append(lag)

    brief = original[0]
    common = {k: brief[k] for k in ("run", "runner", "profile", "sender", "passed", "failures")}
    common.update(ring_mode=data.get("ring_mode"),
                  reader_probe_mib=data.get("reader_probe", {}).get("capacity_mib"), receive_bytes=capacity,
                  capacity_ids=capacity / udp.SIZE, capacity_ms=1000 * capacity / (udp.SIZE * udp.RATE))
    details = []
    for i, loss in enumerate(ranges):
        first, last = loss["first_id"], loss["last_id"]
        start, stop = loss.get("first_send_ms"), loss.get("last_send_ms")
        j = bisect_right(times, start) if start is not None else len(times)
        pause = pauses[j] if j < len(times) else None
        # Both endpoints are open. At an equal timestamp the order of the
        # two observations is unknown, even with separate QPC readers.
        if pause and not (times[j] - pause["gap_ms"] + EPS < start < times[j] - EPS):
            pause = None
        next_id = pause["first_id_after_gap"] if pause else None
        prior = outstanding = None
        if not ordered:
            status = "ambiguous_delivery"
        elif start is None:
            status = "no_send_time"
        elif not pause:
            status = "no_recorded_overlap"
        elif next_id >= first:
            status = "receiver_skips_range"
        else:
            # Only subtract earlier losses in [next_id, first). Previous
            # missing runs before the resumed ID no longer affect the count.
            prior = prefix[i] - prefix[bisect_left(ends, next_id)]
            outstanding = first - next_id - prior
            check(outstanding > 0, "invalid reader rank")
            status = "estimated"
        details.append(dict(common, first_id=first, last_id=last, missing=last-first+1,
                            first_send_ms=start, last_send_ms=stop,
                            near_pulse=near_pulse(start) if start is not None else None,
                            gap_start_ms=times[j]-pause["gap_ms"] if pause else None,
                            gap_ms=pause["gap_ms"] if pause else None,
                            resumed_ms=times[j] if pause else None, next_received_id=next_id,
                            resume_lag_ms=lags[j] if pause else None, status=status,
                            prior_missing_ids=prior, outstanding_ids=outstanding,
                            outstanding_bytes=outstanding*udp.SIZE if outstanding is not None else None,
                            delta_capacity_ids=outstanding-capacity/udp.SIZE if outstanding is not None else None))
    estimates = [r for r in details if r["outstanding_ids"] is not None]
    low = min((r["outstanding_ids"] for r in estimates), default=None)
    high = max((r["outstanding_ids"] for r in estimates), default=None)
    summary = dict(common, duration_s=data["load_minutes"]*60, sent=u["sent"], verified=u["verified"],
                   missing=u["missing"], received_mbps=u["received_mbps"],
                   checkpoint_valid=checkpoint.get("valid"), ring_overflow=checkpoint.get("ring_overflow"),
                   actual_overflows=ring.get("actual"), queued=q.get("queued"), drained=q.get("drained"),
                   queue_dropped=q.get("dropped"), pending=q.get("pending"),
                   tcp_attempts=len(tcp), tcp_failed=sum(row["error"] is not None for row in tcp),
                   receiver_pauses=len(pauses), max_gap_ms=u["max_verification_gap_ms"],
                   max_pause_lag_ms=max(lags, default=None), pulse_guard_ms=GUARD_MS if pulses else None,
                   max_outside_lag_ms=max(outside, default=None),
                   near_pulse_missing=sum(r["missing"] for r in details if r["near_pulse"] is True),
                   outside_missing=sum(r["missing"] for r in details if r["near_pulse"] is False),
                   untimed_missing=sum(r["missing"] for r in details if r["near_pulse"] is None),
                   missing_ranges=len(details), estimated_ranges=len(estimates),
                   estimated_range_missing=sum(r["missing"] for r in estimates),
                   min_outstanding_ids=low, max_outstanding_ids=high)
    return [summary], details


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="run:runner:receipt.json")
    args = parser.parse_args()
    summaries, ranges = [], []
    for spec in args.inputs:
        run, runner, path = spec.split(":", 2)
        check(run.isdecimal() and runner in ("windows-2022", "windows-2025"), "run identity")
        check(not any(r["run"] == run for r in summaries), "duplicate run")
        source, details = rows(json.loads(Path(path).read_bytes()), run, runner)
        summaries.extend(source)
        ranges.extend(details)
    args.out.mkdir(exist_ok=True, parents=True)
    write(args.out / "windows-reader.csv", summaries)
    target = args.out / "windows-reader-ranges.csv"
    if ranges:
        write(target, ranges)
    else:
        target.unlink(missing_ok=True)
    if not all(row["passed"] for row in summaries):
        raise SystemExit("Measurements exported with failed gates")


if __name__ == "__main__":
    main()
