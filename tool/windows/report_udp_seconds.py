"""Export audited 1 s ETW pilot rows, including any fractional drain tail.

Tick offsets start at the first QPC marker. Window numbers are one-based
indices into the original 5 s process and scheduler tables. A 1 s row can
touch two such windows. No process samples are interpolated.
"""
import argparse
from bisect import bisect_left, bisect_right
import json
from pathlib import Path

import report_udp_sustained as report


def rows(data, run, runner):
    summary, windows, _, _ = report.tables(data, run, runner)
    source = summary[0]
    samples = data["samples"]["udp"]
    u = data["udp"]
    detail = u.get("schedule_seconds")
    report.check(source["etw_valid"] and isinstance(detail, dict), "No verified 1 s scheduler trace")
    hz = detail["frequency"]
    boundaries = [s["scheduler_counter"] - detail["first"] for s in samples]
    common = {k: source[k] for k in ("run", "runner", "worker", "ip", "passed", "failures")}
    output = []
    for i, row in enumerate(report.schedule.second_rows(u, samples, hz), 1):
        begin, end = row["begin"], row["end"]
        first = bisect_right(boundaries, begin)
        last = bisect_left(boundaries, end)
        output.append(dict(common, second=i, start_s=begin / hz, end_s=end / hz,
                           duration_ticks=end - begin, **row,
                           xray_pct=100. * row["xray_ticks"] / (end - begin),
                           tun2socks_pct=100. * row["tun2socks_ticks"] / (end - begin),
                           first_5s_window=first, last_5s_window=last,
                           first_5s_etw_pct=windows[first - 1]["schedule_cpu_pct"],
                           last_5s_etw_pct=windows[last - 1]["schedule_cpu_pct"]))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="run:runner:receipt.json")
    args = parser.parse_args()
    output = []
    for spec in args.inputs:
        run, runner, path = spec.split(":", 2)
        report.check(run.isdecimal() and runner in ("windows-2022", "windows-2025"), "run identity")
        report.check(not any(r["run"] == run for r in output), "duplicate run")
        output.extend(rows(json.loads(Path(path).read_bytes()), run, runner))
    args.out.mkdir(exist_ok=True, parents=True)
    report.write(args.out / "windows-seconds.csv", output)
    if not all(row["passed"] for row in output):
        raise SystemExit("Measurements exported with failed gates")


if __name__ == "__main__":
    main()
