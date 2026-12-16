#!/usr/bin/env python3
"""Replay Mac UDP credit pilots/hours from Actions. Export relative clocks only.

Usage: python3 tool/report_mac_udp_soaks.py OUT RUN:ARTIFACT_DIR [RUN:ARTIFACT_DIR ...]
A run directory with one immediate child per architecture also works. Supply all
runs for this index together. A failed gate writes the evidence and exits 1.
For ABBA, keep each pilot's original gate separate from its arm and campaign
decisions. A broken comparison can contain four individually valid pilots.
"""
import argparse
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import tempfile

from report_udp_trials import near, paired, read, require, row
from fixtures.intel_attribution.udp_fifo_cpu import fifo_cpu


REPLAY = Path(__file__).resolve().parent / "fixtures/intel_attribution/udp_soak.py"
ABBA = ("A1", "B1", "B2", "A2")
ABBA_STATUS = ("abba_passed", "abba_arm_passed")
FIFO_STATUS = ("p99_1s_pct", "p99_5s_pct", "cpu_mean_warning")
FIFO_GO = ("read8_packets", "peer_writes", "queue_heads", "queue_queued", "queue_popped",
           "queue_errors", "queue_disposed", "queue_overflow", "spill_started", "spill_resumed",
           "spill_sent", "spill_seen", "spill_pending", "spill_peak", "fifo_used", "fifo_rejected",
           "fifo_disposed", "guard_waits", "guard_resumed", "guard_expired", "guard_cancelled")
FIFO_FLOW = (*FIFO_GO, "hev_reads", "hev_dropped", "fifo_drained")
SUMMARY, INTERVALS = "macos-soaks", "macos-soak-intervals"
KEY = ("run", "arch", "mode")
TOTALS = ("seconds", "sent", "received", "unsent", "lost", "duplicates", "reordered",
          "bad_packets", "mbit_s", "remaining_cpu_pct", "peak_rss_bytes", "max_gap_ms", "max_send_gap_ms")


def target(identity):
    profile, _, arm = identity["mode"].partition("/")
    require(re.fullmatch(r"[1-9][0-9]*", identity["run"]) and identity["arch"] in ("x86_64", "arm64")
            and re.fullmatch(r"credit-(pilot|hour)-(gather-|extended-|fifo-|fifo-reserve-)?ipv[46]", profile), "invalid Mac UDP identity")
    if "/" in identity["mode"]:
        require(arm in ABBA and profile == ("credit-pilot-ipv4" if arm.startswith("A")
                                            else "credit-pilot-gather-ipv4"), "wrong ABBA profile")
    return 180 if "-pilot-" in profile else 3600


def reasons(issues):
    # Never copy untrusted log lines, exception messages or runner paths to CSV.
    codes = set()
    for issue in issues:
        if "cpu clock" in issue.lower():
            codes.add("clock")
            continue
        codes.add(next((k for k in ("cpu", "clock", "timeout", "buffer", "rate", "gap", "stall",
                                    "delivery", "guard", "spill", "reader", "latency", "sender", "probe")
                        if k in issue.lower()), "receipt"))
    return " ".join(sorted(codes))


def replay(folder, work, profile, family):
    # Copy only the expected inert inputs. The script runs from the checkout.
    stem = "fanout-video-" + family + "-guard"
    for filename in [stem + suffix for suffix in (".log", ".txt", "-before.txt", "-after.txt")] + [
            "fanout-spike-control.log"]:
        (work / filename).write_bytes((folder / filename).read_bytes())
    original, = json.loads((folder / "fanout-video.json").read_bytes())
    source = json.loads((folder / "fanout-soak.json").read_bytes())
    raw = (work / (stem + ".log")).read_bytes()
    digest = sha256(raw).hexdigest()
    require(source.get("log_sha256") == digest == original.get("sha256"), "Mac raw log hash mismatch")
    result = subprocess.run([sys.executable, "-B", "-E", "-s", REPLAY, work, profile], cwd=work,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    require(result.returncode in (0, 1) and (work / "fanout-soak.json").is_file(),
            "Mac UDP replay did not produce evidence")
    video, = json.loads((work / "fanout-video.json").read_bytes())
    checked = json.loads((work / "fanout-soak.json").read_bytes())
    require(video == original and checked["profile"] == profile
            and all(checked[k] == source[k] for k in ("profile", "issues", "passed", "total", "log_sha256"))
            and checked["passed"] is (result.returncode == 0) and checked["passed"] is (not checked["issues"]),
            "Mac UDP source disagrees with replay")
    if "-fifo-" in profile:
        require("fifo_cpu" in checked and checked["fifo_cpu"] == source.get("fifo_cpu"),
                "Mac UDP FIFO CPU receipt differs from replay")
    # A contextual peak can differ from a fractional final window. Neither
    # that combined value nor a rounded display number can replace a raw peak.
    require("overview" in checked and "overview" in source and
            all(source["overview"]["active"][k] == checked["overview"]["active"][k]
                for k in ("peak_pct", "peak_end_s", "peak_dt", "samples", "peak_rss_bytes")) and
            all(source["five_second_cpu"][k] == checked["five_second_cpu"][k]
                for k in ("raw_peak", "raw_peak_seconds", "raw_peak_window")),
            "Mac UDP missing or inconsistent active coverage")
    return checked, [json.loads(v.split(b"=", 1)[1]) for v in raw.splitlines() if v.startswith(b"FV_SPIKE=")]


def fifo_drained(counts):
    """Reconcile the bridge independently of drops before Xray or after the HEV read."""
    c = {k: int(counts[k]) for k in FIFO_FLOW[:-1]}
    require(all(v >= 0 and str(v) == str(counts[k]) for k, v in c.items()),
            "invalid FIFO counters")
    limit = 4096 if "-fifo-reserve-" in counts["mode"] else 1024
    return (c["queue_heads"] > 0 and c["queue_queued"] == c["queue_popped"] and
            c["read8_packets"] == c["peer_writes"] == c["hev_reads"] ==
            c["queue_heads"] + c["queue_queued"] + c["spill_sent"] and
            0 < c["queue_overflow"] == c["spill_started"] == c["spill_resumed"] and
            0 < c["spill_peak"] <= min(limit, c["spill_seen"]) and
            c["spill_started"] <= c["spill_sent"] == c["spill_seen"] and
            c["guard_waits"] == c["guard_resumed"] and
            not any(c[k] for k in ("queue_errors", "queue_disposed", "fifo_used", "fifo_disposed",
                                   "fifo_rejected", "spill_pending", "guard_expired", "guard_cancelled")))


def extract(folder, run, work, arm=None):
    profile = json.loads((folder / "fanout-soak.json").read_bytes())["profile"]
    identity = dict(run=run, arch=(folder / "runner.txt").read_text().splitlines()[0],
                    mode=profile + ("/" + arm if arm else ""))
    seconds = target(identity)
    checked, frames = replay(folder, work, profile, profile.split("-")[-1])
    summary = dict(identity, passed=checked["passed"], issues=reasons(checked["issues"]),
                   sha256=checked["log_sha256"],
                   control_sha256=sha256((work / "fanout-spike-control.log").read_bytes()).hexdigest(),
                   target_s=seconds, initial_rss_bytes=frames[0]["rss"],
                   peak_1s_pct=checked["overview"]["active"]["peak_pct"],
                   peak_5s_pct=checked["five_second_cpu"]["raw_peak"],
                   **{k: checked["total"][k] for k in TOTALS})
    if "-fifo-" in profile:
        cpu = checked["fifo_cpu"]
        g = frames[-1]["go"]
        require(g["fifo_enabled"] is True, "missing FIFO marker")
        reads = json.loads((work / "fanout-video.json").read_bytes())[0]["reads"]
        summary.update({k: g[k] for k in FIFO_GO})
        summary.update(hev_reads=reads["packets"], hev_dropped=reads["dropped"])
        summary["fifo_drained"] = fifo_drained(summary)
        summary.update(p99_1s_pct=cpu["one_second"]["p99_pct"],
                       p99_5s_pct=cpu["five_seconds"]["p99_pct"],
                       cpu_mean_warning=cpu["mean_target_warning"])
    samples = []
    ticks = [w for w in read(work, "fanout-spike") if w["state"] != "idle"]
    require(len(ticks) == len(frames) - 4, "Mac sample count mismatch")
    for i, (w, frame) in enumerate(zip(ticks, frames[1:]), 1):
        g = frame["go"]
        samples.append(dict(identity, step_s=1, window=i, end_s=w["end_s"], seconds=w["dt"],
                            sent=w["sent"], verified=w["received"], cpu_pct=w["cpu_pct"],
                            hev_pct=w["hev_pct"], rss_bytes=w["rss_bytes"], go_live=w["go_live"],
                            go_runtime=w["go_runtime"], gc_cycles=int(g["gc_cycles"]), gc_ms=w["gc_ms"],
                            reader_ms=w["reader_ms"], spill_sent=w["spill_sent"], guard_waits=w["guard_waits"]))
    for w in read(work, "fanout-video"):
        # Keep the original raw window value, including any fractional end.
        samples.append(dict(identity, step_s=5, window=w["window"], end_s=w["elapsed_s"],
                            seconds=w["seconds"], sent=w["sent"], verified=w["received"],
                            cpu_pct=w["remaining_cpu_pct"], hev_pct=w["hev_cpu_pct"], rss_bytes=w["rss_bytes"]))
    return summary, samples


def export(out, specs):
    totals, intervals = [], []
    for arg in specs:
        run, path = arg.split(":", 1) if isinstance(arg, str) else arg
        folder = Path(path)
        sources = ([folder] if (folder / "runner.txt").is_file() else
                   sorted(p.parent for p in folder.glob("*/runner.txt")))
        require(sources, "missing Mac UDP runner")
        for source in sources:
            with tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch)
                abba = (source/"fanout-abba.json").is_file()
                if abba:
                    require(not (source/"fanout-soak.json").is_file(), "ambiguous Mac UDP source")
                    subprocess.run([sys.executable, "-B", "-E", "-s", REPLAY.with_name("udp_abba.py"),
                                    source.resolve(), "--restore", root/"legs"], check=True, timeout=180)
                    # Successful restore confirms integrity, including for a
                    # failed campaign. It deliberately does not assert a pass.
                    manifest = json.loads((root/"legs"/"fanout-abba.json").read_bytes())
                    decisions = {a["arm"]: a["passed"] for a in manifest["arms"]}
                for arm in (ABBA if abba else (None,)):
                    folder = root/"legs"/arm if arm else source
                    with tempfile.TemporaryDirectory(dir=root) as work:
                        total, samples = extract(folder, str(run), Path(work), arm)
                    if arm:
                        require(type(decisions[arm]) is bool, "invalid ABBA arm decision")
                        total.update(abba_passed=manifest["passed"], abba_arm_passed=decisions[arm])
                    totals.append(total)
                    intervals.extend(samples)
    require(totals, "no Mac UDP inputs")
    out = Path(out)
    with tempfile.TemporaryDirectory() as tmp:
        # Validate exactly the serialized evidence before publishing either file.
        for table, rows in ((SUMMARY, totals), (INTERVALS, intervals)):
            with (Path(tmp) / (table + ".csv")).open("w", newline="") as stream:
                fields = list(rows[0])
                if table == SUMMARY and "abba_passed" not in fields and any("abba_passed" in r for r in rows):
                    fields.extend(ABBA_STATUS)
                if table == SUMMARY and FIFO_STATUS[0] not in fields and any(FIFO_STATUS[0] in r for r in rows):
                    fields.extend((*FIFO_STATUS, *FIFO_FLOW))
                writer = csv.DictWriter(stream, fields, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        indexed = list(trials(Path(tmp)))
        out.mkdir(parents=True, exist_ok=True)
        for file in Path(tmp).iterdir():
            (out / file.name).write_bytes(file.read_bytes())
    return indexed


def series(record, samples, step):
    result = []
    end = 0.
    for i, w in enumerate((v for v in samples if v["step_s"] == str(step)), 1):
        dt, cpu = float(w["seconds"]), float(w["cpu_pct"])
        count, sent, rss = int(w["verified"]), int(w["sent"]), int(w["rss_bytes"])
        require(int(w["window"]) == i and dt > 0 and float(w["end_s"]) > end and near(w["end_s"], end + dt)
                and min(count, sent) >= 0 and 0 < rss <= int(record["peak_rss_bytes"])
                and math.isfinite(cpu) and math.isfinite(float(w["hev_pct"])), "invalid Mac UDP interval")
        point = dict(start=end, end=float(w["end_s"]), dt=dt, cpu=cpu, sent=sent, count=count, rss=rss)
        if step == 1:
            point.update(gc=int(w["gc_cycles"]), pause=float(w["reader_ms"]))
            require(point["gc"] >= (result[-1]["gc"] if result else 0)
                    and all(0 <= float(w[k]) < math.inf for k in
                            ("go_live", "go_runtime", "gc_ms", "reader_ms", "guard_waits", "spill_sent")),
                    "invalid Mac Go or reader counters")
        result.append(point)
        end = point["end"]
    require(result and near(record["seconds"], end)
            and near(record["remaining_cpu_pct"], sum(w["cpu"]*w["dt"] for w in result) / end)
            and float(record[f"peak_{step}s_pct"]) == max(w["cpu"] for w in result)
            and sum(w["sent"] for w in result) == int(record["sent"])
            and sum(w["count"] for w in result) == int(record["received"]), "Mac UDP totals or peak")
    return result


def indexed(record, samples):
    seconds = target(record)
    require(int(record["target_s"]) == seconds and float(record["seconds"]) > 0
            and bool(record["issues"]) == (record["passed"] == "False")
            and all(re.fullmatch("[a-f0-9]{64}", record[k]) for k in ("sha256", "control_sha256"))
            and near(record["mbit_s"], int(record["received"]) * .01024 / float(record["seconds"])),
            "Mac UDP source decision, speed or target")
    ticks, windows = [series(record, samples, step) for step in (1, 5)]
    initial = int(record["initial_rss_bytes"])
    require(len(ticks)+len(windows) == len(samples) and initial > 0 and
            max(initial, max(w["rss"] for w in ticks)) == int(record["peak_rss_bytes"]), "Mac UDP memory coverage")
    cursor = 0
    for w in windows:
        first = cursor
        while cursor < len(ticks) and ticks[cursor]["end"] <= w["end"]:
            cursor += 1
        data = ticks[first:cursor]
        require(data and near(data[-1]["end"], w["end"]) and data[-1]["rss"] == w["rss"]
                and sum(v["count"] for v in data) == w["count"]
                and near(w["cpu"], sum(v["cpu"]*v["dt"] for v in data) / w["dt"], 1e-5),
                "Mac UDP clock, delivery or CPU alignment")
        w["ticks"] = data
    require(cursor == len(ticks), "unmatched Mac UDP tail")
    full = [w for w in windows if w["dt"] >= 4]
    coverage = (len(ticks) >= seconds and len(full) >= seconds // 5 and ticks[-1]["end"] >= seconds - .1
                and all(v["dt"] <= 1.5 and v["cpu"] >= 0 for v in ticks)
                and all(i <= v["end"] <= i + .5 for i, v in enumerate(ticks[:-1], 1)))
    p1, p5 = float(record["peak_1s_pct"]), float(record["peak_5s_pct"])
    t = row("macOS " + record["arch"], record["run"], record["mode"], record, seconds,
            verified=record["received"], missing=record["lost"], bad=record["bad_packets"],
            speed=record["mbit_s"], gap=max(float(record["max_gap_ms"]), float(record["max_send_gap_ms"])),
            mean=record["remaining_cpu_pct"], peak=max(p1, p5), short_peak=p1,
            memory=int(record["peak_rss_bytes"])/2**20, windows=[w["cpu"] for w in full],
            rates=[w["count"] * .01024 / w["dt"] for w in full])
    if "-fifo-" in record["mode"]:
        drained = fifo_drained(record)
        require(record["fifo_drained"] == str(drained), "Mac UDP FIFO drain decision")
        if record["passed"] == "True":
            # One control datagram precedes the timed traffic.
            require(drained and int(record["read8_packets"]) == int(record["sent"]) + 1 and
                    int(record["hev_dropped"]) == 0, "Mac UDP passed with FIFO or path loss")
        # The cross-platform row preserves raw maxima and flags every excursion
        # by default. Change only this experiment's CPU decision, never the data.
        over_limit = False
        for step, points in ((1, ticks), (5, windows)):
            cpu, issues = fifo_cpu(((v["dt"], v["cpu"]) for v in points), step, seconds)
            require(cpu["p99_pct"] == float(record[f"p99_{step}s_pct"]), "Mac UDP FIFO CPU percentile")
            over_limit |= cpu["p99_pct"] >= 50 or cpu["raw_peak_pct"] >= 300
            if any("clock" in issue for issue in issues):
                coverage = False
        require(record["cpu_mean_warning"] == str(float(record["remaining_cpu_pct"]) >= 35),
                "Mac UDP FIFO mean CPU warning")
        flags = t["flags"].split()
        if not over_limit:
            flags = [k for k in flags if k != "cpu"]
        elif "cpu" not in flags:
            flags.append("cpu")
        if "latency" in record["issues"].split():
            flags.append("latency")
        t["flags"] = " ".join(flags)
        if not coverage:
            require(t["source_passed"] == "False", "Mac UDP FIFO incomplete clock")
    else:
        require(not any(record.get(k) for k in (*FIFO_STATUS, *FIFO_FLOW)), "unexpected FIFO receipt")
    if t["source_passed"] == "True":
        require(not set(t["flags"].split()) - {"short"} and sum(v["pause"] > 0 for v in ticks) == 3,
                "Mac UDP passed despite failed gates")
    if seconds < 3600:
        t["flags"] = (t["flags"] + " pilot").strip()
    if not coverage:
        t["flags"] = (t["flags"] + " incomplete").strip()
    if record.get("abba_passed") == "False":
        t["flags"] += " abba_failed"
    if record.get("abba_arm_passed") == "False":
        t["flags"] += " abba_arm_failed"
    return t, windows, initial


def groups(progress_dir):
    if not progress_dir:
        return
    folder = Path(progress_dir)
    present = [(folder / (name + ".csv")).exists() for name in (SUMMARY, INTERVALS)]
    if not any(present):
        return
    require(all(present), "incomplete Mac soak tables")
    seen, sequences = set(), {}
    # Validate all four decisions before yielding even the first pilot.
    batches = list(paired(folder, SUMMARY, INTERVALS, KEY))
    for record, _ in batches:
        require(record["sha256"] not in seen, "duplicate Mac UDP evidence")
        seen.add(record["sha256"])
        campaign, arm = (record.get(k, "") for k in ABBA_STATUS)
        if "/" in record["mode"]:
            require(arm in ("True", "False") and (arm == "False" or record["passed"] == "True"),
                    "invalid ABBA arm decision")
            seq = sequences.setdefault((record["run"], record["arch"]), [])
            seq.append((record["mode"].split("/")[1], campaign, arm))
        else:
            require(campaign == arm == "", "unexpected ABBA decision")
    for seq in sequences.values():
        require(tuple(name for name, _, _ in seq) == ABBA, "incomplete ABBA sequence")
        expected = str(all(arm == "True" for _, _, arm in seq))
        require(all(campaign == expected for _, campaign, _ in seq), "ABBA campaign decision mismatch")
    for record, samples in batches:
        yield indexed(record, samples)


def trials(progress_dir):
    for trial, _, _ in groups(progress_dir):
        yield trial


def minutes(progress_dir, trial):
    """Use whole source windows for means and bytes, including every tail once.

    Boundary-crossing samples count towards both neighboring peak checks.
    The final minute includes any extra elapsed drain time. No packet split,
    extrapolation, or clipping of a fractional peak.
    """
    matches = [group for group in groups(progress_dir)
               if all(group[0][k] == trial[k] for k in ("platform", "trial", "mode"))]
    require(len(matches) == 1, "Mac UDP minute identity")
    actual, windows, initial = matches[0]
    require(actual["flags"] == trial["flags"] and near(actual["cpu_peak_pct"], float(trial["cpu_peak_pct"])),
            "stale Mac UDP trial")
    count = actual["target_s"] // 60
    ticks = [v for w in windows for v in w["ticks"]]
    for i in range(count):
        start, end = 60*i, 60*(i+1)
        subset = windows[12*i:None if i+1 == count else 12*(i+1)]
        if not subset:
            continue

        def peak(rows, observed):
            return max([w["cpu"] for w in rows] +
                       [w["cpu"] for w in observed if w["start"] < end and start < w["end"]])

        block = [v for w in subset for v in w["ticks"]]
        elapsed = sum(w["dt"] for w in subset)
        verified = sum(w["count"] for w in subset)
        rss = [v["rss"] / 2**20 for v in block]
        units = [w["cpu"]*w["dt"]*10000/w["count"] for w in subset
                 if w["count"] and w["dt"] >= 4 and not any(v["pause"] for v in w["ticks"])]
        p1 = peak(block, ticks)
        yield dict(platform=trial["platform"], trial=trial["trial"], mode=trial["mode"], flags=trial["flags"],
                   start_s=start, end_s=end, sampled_s=elapsed, verified=verified,
                   mbit_s=verified*.01024/elapsed, zero_payload_windows=sum(w["count"] == 0 for w in subset),
                   tcp_windows=0, cpu_pct=sum(w["cpu"]*w["dt"] for w in subset)/elapsed,
                   cpu_peak_pct=max(p1, peak(subset, windows)), cpu_1s_peak_pct=p1,
                   worker_gap_windows=None, etw_pct=None, etw_peak_pct=None, cost_clock="process",
                   quiet_windows=len(units), quiet_us_per_packet=median(units) if units else None,
                   rss_mib=median(rss), peak_rss_mib=max(max(rss), initial/2**20 if not i else 0),
                   private_mib=None, go_sample_s=block[-1]["end"], go_alloc_bytes=None, go_sys_bytes=None,
                   go_gc_count=block[-1]["gc"], go_pause_ns=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("specs", nargs="+", help="run:artifact_directory")
    args = parser.parse_args()
    rows = export(args.out, args.specs)
    print(len(rows), "Mac UDP pilots/hours indexed")
    if any(r["source_passed"] != "True" or {"incomplete", "abba_failed"}.intersection(r["flags"].split())
           for r in rows):
        raise SystemExit("Failed gates retained in the Mac UDP tables")


if __name__ == "__main__":
    main()
