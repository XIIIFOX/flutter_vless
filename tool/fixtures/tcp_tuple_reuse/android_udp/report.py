"""Audit local Android VPN UDP receipts. Retain failed trials and their original metrics."""
import argparse
from bisect import bisect_left
import csv
import json
from pathlib import Path
import re

from build import CANDIDATE_HASH, NATIVE, QUEUE_HASH
from fin_probe import client as fin

ROLES = ("tun", "client", "server")
DIAGNOSTIC = ("pause", "guard", "readback", "tuned")
WITH_COUNTERS = (*DIAGNOSTIC, "candidate")
PRESSURE_MODES = ("burst", "buffer", "paced", "both", "steady", "narrow")
SIZE = 1280
RATE = 4096
NS = 10**9


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def counter(value):
    return type(value) is int and value >= 0


def pressure(r, trial):
    p = r.get("pressure")
    if p is None:
        return
    mode = p["mode"]
    check(r["arm"] == "candidate" and mode in PRESSURE_MODES, "unexpected pressure arm")
    request = 262144 if mode in ("buffer", "both", "steady") else 8192 if mode == "narrow" else 0
    paced = mode in ("paced", "both", "steady")
    check(p["server_request"] == request and p["paced"] is paced and p["server_readback"] is None,
          "server configuration or unsupported readback claim")
    check(counter(p["standalone_before"]) and p["standalone_before"] > 0 and
          p["standalone_after"] == (2*request if request else p["standalone_before"]),
          "independent socket control failed")
    planned = p["planned_pause_ms"]
    check(counter(planned) and counter(p["pause_ns"]) and
          ((planned == 0 and p["pause_ns"] == 0) if mode == "steady" else
           (planned in (45, 136) and planned*10**6 <= p["pause_ns"] <= (planned+20)*10**6)),
          "unexpected source pause")
    for role, expected in (("send", r["sent"]), ("sink", r["verified"])):
        meter = p[role]
        check(meter["total"] == expected and counter(meter["max10"]) and counter(meter["max100"]) and
              0 < meter["max10"] <= meter["max100"] <= expected, "incomplete rolling observations")
        for ms in (10, 100):
            trial[f"{role}_max_{ms}ms"] = meter["max" + str(ms)]
    trial.update(pressure=mode, server_request=request, standalone_before=p["standalone_before"],
                 standalone_after=p["standalone_after"], planned_pause_ms=planned,
                 source_pause_ms=p["pause_ns"]/1e6,
                 paced=paced, by_deadline=max(r["end_ns"], r["last_ns"]) <= r["start_ns"] + r["seconds"]*NS)
    trial["passed"] = trial["passed"] and trial["by_deadline"]


def schedule(seconds):
    check(seconds in (120, 3600), "unexpected combined duration")
    return (1200, 2400, 3300) if seconds == 3600 else (10, 40, 70)


def tcp_waves(r, trial, intervals):
    """Audit the fixed TCP schedule independently of the UDP byte counter."""
    tcp = r["tcp"]
    half_close = "client_half_close" in tcp
    if half_close:
        check(tcp["client_half_close"] is True, "invalid client half-close label")
        trial["tcp_client_half_close"] = True
    if "client_control" in tcp or "tcp_slots" in tcp or "client_tcp_policy" in tcp:
        expected = "client-uplink2" if "client_tcp_policy" in tcp else "client-pool32"
        check(not half_close and tcp.get("client_control") == expected and
              counter(tcp.get("tcp_slots")) and tcp["tcp_slots"] == 32, "invalid paired TCP worker pool")
        trial.update(tcp_client_control=expected, tcp_slots=32)
    if "client_tcp_policy" in tcp:
        policy = tcp["client_tcp_policy"]
        check(not half_close and policy == dict(network="tcp", tcp_level=1, uplinkOnly=2, udp_level=0)
              and all(counter(policy[key]) for key in ("tcp_level", "uplinkOnly", "udp_level")),
              "invalid TCP-only VLESS client timer")
        trial["tcp_client_uplink_only_s"] = policy["uplinkOnly"]
    seconds, begin = r["seconds"], r["start_ns"]
    check(trial.get("pressure") == "steady", "unexpected combined mode")
    offsets = schedule(seconds)
    check(len(tcp["rows"]) == 600 and counter(tcp["replies"]) and counter(tcp["peerErrors"]),
          "incomplete TCP evidence")
    sent = [s["sent"] for s in r["samples"]]
    check(all(counter(n) for n in sent) and sent[0] == 0 and sent[-1] == r["sent"] and
          all(a <= b for a, b in zip(sent, sent[1:])), "inconsistent simultaneous UDP sender")
    times = [s["ns"] for s in r["samples"][:seconds+1]]
    for window in intervals:
        window.update(wave=0, tcp_attempts=0, tcp_verified=0)

    def account(t, key):
        # Match the actual CPU sample ending at or after this event.
        index = bisect_left(times, t)
        check(0 < index <= seconds, "TCP event outside sampled load")
        intervals[index-1][key] += 1
        intervals[seconds + (index-1)//5][key] += 1

    waves = []
    for wave, offset in enumerate(offsets):
        start = begin + offset * NS
        stop = start + 20 * NS
        for w in intervals:
            i = w["end_s"]
            if times[i] > start and times[i-w["step_s"]] < stop:
                w["wave"] = wave + 1
        overlap = [w for w in intervals[:seconds] if w["wave"] == wave + 1]
        check(overlap, "no UDP CPU samples during TCP wave")
        out = dict(trial=trial["trial"], wave=wave+1, offset_s=offset, fresh_ok=0, repeat_ok=0,
                   connect_timeouts=0, other_errors=0, missed_slots=0, max_late_ms=0,
                   max_connect_ms=0, max_payload_ms=0, max_total_ms=0,
                   peak_1s_pct=max(w["cpu_pct"] for w in overlap),
                   peak_rss_mib=max(w["rss_mib"] for w in overlap),
                   min_udp_mbps=min(w["verified"] * SIZE * 8 / w["elapsed_s"] / 1e6 for w in overlap))
        for i in range(200):
            n = wave * 200 + i
            row = tcp["rows"][n]
            repeat = 100 <= i < 120
            check(all(counter(row[k]) for k in ("id", "port", "start_ns", "end_ns")) and
                  row["id"] == n and row["port"] == 23000 + n - (100 if repeat else 0),
                  "incorrect TCP tuple or order")
            t, end = row["start_ns"], row["end_ns"]
            late = t - (start + i * (NS//10))
            check(0 <= late and t <= end, "invalid TCP clock")
            if "connected_ns" in row:
                check(counter(row["connected_ns"]) and t <= row["connected_ns"] <= end,
                      "invalid TCP connect time")
            if "payload_ns" in row:
                check("connected_ns" in row and counter(row["payload_ns"]) and
                      row["connected_ns"] <= row["payload_ns"] <= end, "invalid TCP payload time")
            if "half_close_ns" in row:
                check(half_close and "connected_ns" in row and counter(row["half_close_ns"]) and
                      row["connected_ns"] <= row["half_close_ns"] <= row.get("payload_ns", end),
                      "invalid TCP client half-close time")
            if "eof_ns" in row:
                check(half_close and "payload_ns" in row and counter(row["eof_ns"]) and
                      row["payload_ns"] <= row["eof_ns"] <= end, "invalid TCP EOF time")
            if half_close:
                check(("payload_ns" not in row or "half_close_ns" in row) and
                      (row.get("verified") is not True or "eof_ns" in row),
                      "incomplete client shutdown or EOF timing")
            out["max_late_ms"] = max(out["max_late_ms"], late / 1e6)
            out["max_total_ms"] = max(out["max_total_ms"], (end - t) / 1e6)
            if row.get("failure") == "late":
                check(late >= NS//10 and row.get("error") == "MissedSlot" and
                      "verified" not in row and end == t, "incorrect missed slot")
                out["missed_slots"] += 1
                continue
            check(late < NS//10, "TCP attempt outside its slot")
            account(t, "tcp_attempts")
            if row.get("verified") is True:
                check("failure" not in row and "error" not in row and
                      "payload_ns" in row, "invalid TCP exchange")
                account(end, "tcp_verified")
                out["repeat_ok" if repeat else "fresh_ok"] += 1
                out["max_connect_ms"] = max(out["max_connect_ms"], (row["connected_ns"] - t)/1e6)
                out["max_payload_ms"] = max(out["max_payload_ms"], (row["payload_ns"] - t)/1e6)
            else:
                check(row["failure"] in ("bind", "connect", "exchange") and row["error"] and
                      "verified" not in row, "unknown TCP verdict")
                timeout = row["failure"] == "connect" and row["error"] == "SocketTimeoutException"
                out["connect_timeouts" if timeout else "other_errors"] += 1
        out["passed"] = (out["fresh_ok"] == 180 and out["repeat_ok"] == 20 and out["max_total_ms"] < 1000
                         and all(w["verified"] > 0 and not w["ge50"] for w in overlap)
                         and min(r["last_ns"], r["end_ns"]) >= stop)
        waves.append(out)
    trial.update(scope="hour" if seconds == 3600 else "screen", tcp_replies=tcp["replies"],
                 tcp_peer_errors=tcp["peerErrors"], tcp_waves_ok=sum(w["passed"] for w in waves))
    for key in ("fresh_ok", "repeat_ok", "connect_timeouts", "other_errors", "missed_slots"):
        trial["tcp_" + key] = sum(w[key] for w in waves)
    trial["passed"] = (trial["passed"] and r["send_gap_ns"] < NS and trial["tcp_waves_ok"] == 3 and
                       tcp["replies"] == 600 and tcp["peerErrors"] == 0)
    return waves


def tcp_attempts(name, r):
    """Keep offsets for each exchange without exposing ports or the guest clock."""
    begin = r["start_ns"]
    offsets = schedule(r["seconds"])
    times = [s["ns"] for s in r["samples"][:r["seconds"]+1]]
    for row in r["tcp"]["rows"]:
        wave, slot = divmod(row["id"], 200)
        planned = offsets[wave] * NS + slot * (NS//10)
        start, end = row["start_ns"], row["end_ns"]
        connected, payload = row.get("connected_ns"), row.get("payload_ns")
        status = row.get("failure", "verified")
        sample = bisect_left(times, start)
        yield dict(trial=name, wave=wave+1, slot=slot,
                   kind="reuse" if 100 <= slot < 120 else "original" if slot < 20 else "fresh",
                   planned_ms=planned // 10**6, late_ms=(start - begin - planned)/1e6,
                   status=status, timeout=row.get("error") == "SocketTimeoutException",
                   connect_ms=(connected-start)/1e6 if connected is not None else None,
                   payload_ms=(payload-start)/1e6 if payload is not None else None,
                   total_ms=(end-start)/1e6, sample_1s=sample if sample < len(times) else None)


def tcp_phases(name, r):
    """Compare the post-payload interval on both APKs. Only half-close timed EOF directly."""
    for row in r["tcp"]["rows"]:
        wave, slot = divmod(row["id"], 200)
        start, end = row["start_ns"], row["end_ns"]
        fin, eof, body = row.get("half_close_ns"), row.get("eof_ns"), row.get("payload_ns")
        yield dict(trial=name, wave=wave+1, slot=slot, client_half_close="client_half_close" in r["tcp"],
                   verified=row.get("verified") is True,
                   shutdown_ms=(fin-start)/1e6 if fin is not None else None,
                   payload_ms=(body-start)/1e6 if body is not None else None,
                   post_payload_ms=(end-body)/1e6 if body is not None else None,
                   eof_wait_ms=(eof-body)/1e6 if eof is not None else None,
                   local_close_ms=(end-eof)/1e6 if eof is not None else None,
                   total_ms=(end-start)/1e6, ge1s=end-start >= NS)


def audit(name, r, waves=None):
    seconds = r["seconds"]
    check(type(seconds) is int and seconds % 5 == 0 and 5 <= seconds <= 3600, "duration")
    check(r["arm"] in ("stock", "patched", *WITH_COUNTERS) and r["qualified"] is True and
          r["xray_ws"] is True and r["workerAlive"] is True, "path or liveness")
    check(re.fullmatch(r"[a-f0-9]{64}", r["apk_sha256"]), "APK identity")
    if r["arm"] == "candidate":
        check(r.get("worker_sha256") == CANDIDATE_HASH, "clean worker digest")
    if r["arm"] not in DIAGNOSTIC:
        check("capacity" not in r, "unexpected instrumented receiver")
    check(all(counter(r[k]) for k in ("planned", "sent", "verified", "missing", "firstMissing", "bad",
                                      "reordered", "duplicates", "max_gap_ns", "send_gap_ns",
                                      "start_ns", "end_ns", "last_ns", "sink_capacity")), "summary counters")
    rows = r["samples"]
    hz, page = r["ticks_hz"], r["page_bytes"]
    check(type(hz) is int and hz > 0 and page in (4096, 16384), "units")
    check(len(rows) >= seconds + 2 and rows[0]["verified_bytes"] == 0 and
          rows[-1]["verified_bytes"] == r["verified"] * SIZE, "missing samples or drain")
    check(0 <= r["start_ns"] - rows[0]["ns"] < NS / 5 and
          r["start_ns"] < r["last_ns"] <= rows[-1]["ns"] and
          r["start_ns"] < r["end_ns"] <= rows[-1]["ns"], "clock")
    for row in rows:
        check(all(counter(row[k]) for k in ("ns", "read_ns", "verified_bytes")) and
              all(counter(row[role][k]) for role in ROLES for k in ("ticks", "rss_pages")), "sample counters")
    for a, b in zip(rows, rows[1:]):
        check(b["ns"] > a["ns"] and b["verified_bytes"] >= a["verified_bytes"] and
              b["verified_bytes"] % SIZE == 0, "sample order")
        for role in ROLES:
            check(b[role]["ticks"] >= a[role]["ticks"] >= 0 and
                  b[role]["rss_pages"] > 0 and a[role]["rss_pages"] > 0, "worker counters")
    check(r["planned"] == seconds * RATE and r["planned"] >= r["sent"] >= r["verified"] >= 0 and
          r["missing"] == r["sent"] - r["verified"] and 0 <= r["firstMissing"] <= r["sent"], "ID balance")
    check(r["missing"] > 0 or r["firstMissing"] == r["sent"], "inconsistent missing ID")
    common = dict(trial=name, arm=r["arm"])
    intervals = []
    for step in (1, 5):
        for i in range(0, seconds, step):
            a, b = rows[i], rows[i+step]
            elapsed = (b["ns"] - a["ns"]) / NS
            line = dict(common, step_s=step, end_s=i+step, elapsed_s=elapsed, elapsed_ns=b["ns"] - a["ns"],
                        read_ns=b["read_ns"],
                        verified=(b["verified_bytes"] - a["verified_bytes"]) // SIZE)
            line["sent"] = b["sent"] - a["sent"] if "sent" in b and "sent" in a else None
            line["max_send_gap_so_far_ns"] = b.get("send_gap_ns")
            line["max_gap_so_far_ns"] = b.get("max_gap_ns")
            for role in ROLES:
                delta = b[role]["ticks"] - a[role]["ticks"]
                line[role + "_ticks"] = delta
                line[role + "_pct"] = delta * 100 / (hz * elapsed)
                line[role + "_rss_mib"] = b[role]["rss_pages"] * page / 2**20
            line["cpu_pct"] = line["tun_pct"] + line["client_pct"]
            line["rss_mib"] = line["tun_rss_mib"] + line["client_rss_mib"]
            line["ge50"] = int(2 * NS * (line["tun_ticks"] + line["client_ticks"]) >= hz * line["elapsed_ns"])
            intervals.append(line)
    one = intervals[:seconds]
    first, last = rows[0], rows[seconds]
    duration = (last["ns"] - first["ns"]) / NS
    elapsed = max(seconds, (max(r["end_ns"], r["last_ns"]) - r["start_ns"]) / NS)
    trial = dict(common, seconds=seconds, ticks_hz=hz, verified=r["verified"], planned=r["planned"],
                 sent=r["sent"], missing=r["missing"], unsent=r["planned"] - r["sent"],
                 duplicates=r["duplicates"], bad=r["bad"], reordered=r["reordered"],
                 first_missing=r["firstMissing"] if r["missing"] else "",
                 received_mbps=r["verified"] * SIZE * 8 / elapsed / 1e6,
                 last_send_ms=(r["end_ns"] - r["start_ns"])/1e6,
                 last_verified_ms=(r["last_ns"] - r["start_ns"])/1e6,
                 max_gap_ms=r["max_gap_ns"]/1e6, max_send_gap_ms=r["send_gap_ns"]/1e6,
                 cpu_elapsed_s=duration, cpu_windows=seconds, after_last_sample=r["verified"]-last["verified_bytes"]//SIZE,
                 max_read_ms=max(x["read_ns"] for x in rows) / 1e6, sink_capacity=r["sink_capacity"])
    for role in ROLES:
        trial[role + "_mean_pct"] = (last[role]["ticks"] - first[role]["ticks"]) * 100 / (hz * duration)
        trial[role + "_peak_pct"] = max(x[role+"_pct"] for x in one)
        trial[role + "_start_rss_mib"] = first[role]["rss_pages"] * page / 2**20
        trial[role + "_end_rss_mib"] = last[role]["rss_pages"] * page / 2**20
        trial[role + "_peak_rss_mib"] = max(x[role]["rss_pages"] for x in rows) * page / 2**20
    trial["mean_pct"] = trial["tun_mean_pct"] + trial["client_mean_pct"]
    trial["peak_1s_pct"] = max(x["cpu_pct"] for x in one)
    trial["peak_5s_pct"] = max(x["cpu_pct"] for x in intervals[seconds:])
    trial["ge50_1s"] = sum(line["ge50"] for line in one)
    trial["ge50_5s"] = sum(line["ge50"] for line in intervals[seconds:])
    for bound in ("start", "end"):
        trial[bound + "_rss_mib"] = sum(trial[k + "_" + bound + "_rss_mib"] for k in ("tun", "client"))
    trial["peak_rss_mib"] = max(sum(x[k]["rss_pages"] for k in ("tun", "client")) for x in rows)*page/2**20
    # Keep all native tick growth in the drain visible, even for an incomplete final group.
    tail = sum(rows[-1][k]["ticks"] - last[k]["ticks"] for k in ("tun", "client"))
    trial["drain_ticks"] = tail
    trial["last_1s_with_drain_pct"] = one[-1]["cpu_pct"] + 100 * tail / (hz * one[-1]["elapsed_s"])
    trial["complete"] = (all(.8 <= x["elapsed_s"] <= 1.2 and x["verified"] > 0 for x in one)
                         and all(x["tun_pct"] > 0 and x["client_pct"] > 0 for x in intervals[seconds:])
                         and abs(duration - seconds) < .2)
    trial["passed"] = (trial["complete"] and trial["received_mbps"] >= 41.93 and r["planned"] == r["verified"]
                       and not (r["duplicates"] or r["bad"] or r["reordered"]) and r["highest"] == r["planned"]-1
                       and trial["ge50_1s"] == trial["ge50_5s"] == 0
                       and 2 * NS * (tail + one[-1]["tun_ticks"] + one[-1]["client_ticks"]) < hz * one[-1]["elapsed_ns"]
                       and trial["max_gap_ms"] < 1000)
    cap = r.get("capacity", {})
    trial.update(buffer_before=cap.get("before"), buffer_after=cap.get("after"),
                 trigger_us=cap.get("window_us"), induced_pause_us=cap.get("pause_us"))
    if r["arm"] in DIAGNOSTIC:
        check(cap["mode"] == r["arm"] and 0 <= cap["window_us"] <= 100000 and cap["before"] > 0,
              "controlled observation missing")
        if r["arm"] in ("tuned", "guard"):
            check(cap["before"] < cap["after"] == 524288, "buffer promotion unconfirmed")
        else:
            check(cap["before"] == cap["after"], "unexpected control change")
        if r["arm"] in ("pause", "guard"):
            check(40000 <= cap["pause_us"] <= 60000, "pause not controlled")
        else:
            check(cap["pause_us"] == 0, "unexpected pause")
    trial["apk_sha256"] = r["apk_sha256"]
    if r["arm"] in DIAGNOSTIC:
        trial["tun_sha256"] = QUEUE_HASH
    elif r["arm"] == "candidate":
        trial["tun_sha256"] = r["worker_sha256"]
    else:
        trial["tun_sha256"] = NATIVE["lib" + r["arm"] + ".so"]
    trial["xray_sha256"] = NATIVE["libxray.so"]
    pressure(r, trial)
    if "tcp" in r:
        groups = tcp_waves(r, trial, intervals)
        if waves is not None:
            waves.extend(groups)
    fin.audit(r, trial)
    return trial, intervals


def diagnostic(path, row):
    trace = path.with_name(path.stem + "-drops.jsonl")
    if not trace.exists():
        check(row["arm"] not in WITH_COUNTERS, "missing socket counters")
        return []
    roles = ("origin", "server", "client", "tun", "sink")
    snapshots = []
    for line in trace.read_text().splitlines():
        raw = json.loads(line)
        check(all(type(raw.get(k)) is int and raw[k] >= 0 for k in ("InErrors", "RcvbufErrors")),
              "invalid device-wide UDP counters")
        drops = raw.get("drops", {})
        check(set(drops).issubset(roles) and all(type(n) is int and n >= 0 for n in drops.values()),
              "invalid per-socket drops")
        item = dict(trial=path.stem, stage=raw["stage"], guest_in_errors=raw["InErrors"],
                    guest_rcvbuf_errors=raw["RcvbufErrors"])
        item.update({role+"_drops": drops.get(role) for role in roles})
        item["socket_drop_total"] = sum(drops.values()) if len(drops) == len(roles) else None
        snapshots.append(item)
    if row["arm"] in WITH_COUNTERS:
        check(len(snapshots) >= 3 and snapshots[0]["stage"] == "before" and snapshots[-1]["stage"] == "after",
              "missing before/after UDP counters")
        live = [s for s in snapshots if s["socket_drop_total"] is not None]
        check(live, "no complete socket observation")
        for a, b in zip(live, live[1:]):
            check(all(a[k+"_drops"] <= b[k+"_drops"] for k in roles), "socket counter reset")
        for a, b in zip(snapshots, snapshots[1:]):
            check(a["guest_in_errors"] <= b["guest_in_errors"] and
                  a["guest_rcvbuf_errors"] <= b["guest_rcvbuf_errors"], "kernel counter reset")
    return snapshots


def annotate_drops(row, snapshots):
    complete = bool(snapshots and snapshots[0]["stage"] == "before" and snapshots[-1]["stage"] == "after")
    live = [s for s in snapshots if s["socket_drop_total"] is not None]
    row["socket_samples"] = len(live)
    row["last_live_socket_drops"] = live[-1]["socket_drop_total"] if live else None
    for key in ("guest_in_errors", "guest_rcvbuf_errors"):
        row[key + "_delta"] = snapshots[-1][key] - snapshots[0][key] if complete else None
    # Guest-wide errors may be unrelated to this package. Only its own sockets
    # can fail an otherwise complete trial by this additional check.
    if any(s["socket_drop_total"] for s in live):
        row["passed"] = False


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k,v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--require-combined-hour", action="store_true",
                        help="Require a complete simultaneous one-hour TCP and UDP benchmark")
    control = parser.add_mutually_exclusive_group()
    control.add_argument("--require-half-close", action="store_true", help="Reject ordinary full-duplex inputs")
    control.add_argument("--require-client-uplink2", action="store_true", help="Require the 2 s VLESS client timer")
    control.add_argument("--require-client-pool32", action="store_true", help="Require the paired 32-slot control")
    parser.add_argument("receipts", nargs="+", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    trials, intervals, drops, waves, attempts, phases = [], [], [], [], [], []
    seen = set()
    for path in args.receipts:
        receipt = json.loads(path.read_text(encoding="utf-8"))
        result, windows = audit(path.stem, receipt, waves)
        check(not args.require_half_close or "tcp_client_half_close" in result,
              "expected client half-close evidence")
        check(not args.require_client_uplink2 or "tcp_client_uplink_only_s" in result,
              "expected TCP client timer evidence")
        check(not args.require_client_pool32 or result.get("tcp_client_control") == "client-pool32",
              "expected 32-slot TCP client control")
        check(not trials or ("tcp_client_half_close" in trials[0]) == ("tcp_client_half_close" in result),
              "report TCP client shutdown variants separately")
        check(not trials or trials[0].get("tcp_client_control") == result.get("tcp_client_control"),
              "report TCP timer variants separately")
        check(not trials or trials[0].get("fin_mode") == result.get("fin_mode"),
              "report FIN controls separately")
        check(not trials or ("tcp_waves_ok" in trials[0]) == ("tcp" in receipt),
              "report combined trials separately")
        if "tcp" in receipt:
            attempts.extend(tcp_attempts(path.stem, receipt))
            phases.extend(tcp_phases(path.stem, receipt))
        check(not trials or ("pressure" in trials[0]) == ("pressure" in result),
              "report pressure experiments separately from regular trials")
        identity = (receipt["start_ns"], receipt["end_ns"])
        check(identity not in seen and all(t["trial"] != path.stem for t in trials), "duplicate trial")
        seen.add(identity)
        progress = path.with_name(path.stem + "-progress.jsonl")
        if progress.exists():
            check(receipt["samples"] == [json.loads(s) for s in progress.read_text().splitlines()],
                  "checkpoint mismatch")
        if result["arm"] in WITH_COUNTERS:
            check(progress.exists() and path.with_name(path.stem + "-drops.jsonl").exists(),
                  "missing instrumented trial data")
        observations = diagnostic(path, result)
        annotate_drops(result, observations)
        drops.extend(observations)
        intervals.extend(windows)
        trials.append(result)
        print(path.stem, "passed" if result["passed"] else "failed",
              result["verified"], "loss", result["missing"], "Mbit/s", round(result["received_mbps"], 5),
              "CPU", *[round(result[k], 3) for k in ("tun_mean_pct","client_mean_pct","mean_pct","peak_1s_pct","peak_5s_pct")],
              "RSS", round(result["peak_rss_mib"], 2))
    prefix = "android-udp-pressure" if "pressure" in trials[0] else "android-udp"
    if waves:
        prefix = "android-udp-half-close" if "tcp_client_half_close" in trials[0] else "android-udp-combined"
        if "tcp_client_control" in trials[0]:
            prefix = "android-udp-" + trials[0]["tcp_client_control"]
        if "fin_mode" in trials[0]:
            prefix += "-" + trials[0]["fin_mode"]
        write(args.out / f"{prefix}-waves.csv", waves)
        write(args.out / f"{prefix}-tcp.csv", attempts)
        write(args.out / f"{prefix}-phases.csv", phases)
    write(args.out / f"{prefix}-trials.csv", trials)
    write(args.out / f"{prefix}-windows.csv", intervals)
    if drops:
        write(args.out / f"{prefix}-drops.csv", drops)
    if not all(row["passed"] for row in trials):
        raise SystemExit("Failed UDP trials retained in evidence")
    if args.require_combined_hour and not any(row.get("scope") == "hour" for row in trials):
        raise SystemExit("No complete simultaneous TCP and UDP hour")


if __name__ == "__main__":
    main()
