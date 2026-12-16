"""Report CPU shares for the development-only iOS UDP thread fixture."""
import argparse
import csv
import json
import math
import re
from pathlib import Path

MIB = 1024 ** 2
ROLES = ("go", "hev", "user", "system")
FLOW_COUNTS = ("sent", "received", "unsent", "lost", "duplicates", "reordered",
               "badPackets", "wrongClient", "verifiedBytes")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def series(samples, start, end, *, keep_incomplete=False, aborted=False, channels=False, anchored=False):
    rows = []
    for a, b in zip(samples, samples[1:]):
        left, right = (s["uptime_ns"] / 1e9 - start for s in (a, b))
        require(right > left, "non-increasing clock")
        if not anchored and (left < 0 or right > end - start):
            continue
        dt = right - left
        limit = 0 if anchored and (a["kind"] == 1 or b["kind"] == 2) else 4
        require(limit <= dt <= 6, "missing watchdog interval")
        for sample in (a, b):
            require(all(type(sample[k]) is int and sample[k] >= 0
                        for k in ("go", "hev", "missed", "left", "added")), "invalid worker count")
            require((channels and keep_incomplete) or (sample["hev"] == 1 and sample["go"] > 0),
                    "missing worker")
        missed = a["missed"] + b["missed"]
        require(keep_incomplete or not missed, "incomplete thread observation")
        rates = {k: (b[k + "_us"] - a[k + "_us"]) / (dt * 10000) for k in ROLES}
        require(min(rates.values()) >= 0, "counter regression")
        for role in ("go", "hev"):
            field = role + "_sys_us"
            if channels and keep_incomplete and any(
                    not s[role] or (role == "hev" and s[role] != 1) for s in (a, b)):
                rates[role] = rates[role + "_sys"] = None
                continue
            require((channels and keep_incomplete) or (field in a) == (field in b), "partial kernel counts")
            value = (b[field] - a[field]) / (dt * 10000) if field in a and field in b else None
            require(value is None or 0 <= value <= rates[role], "invalid kernel delta")
            rates[role + "_sys"] = value
        cpu = rates["user"] + rates["system"]
        other = cpu - rates["go"] - rates["hev"] if None not in (rates["go"], rates["hev"]) else None
        rows.append(dict(start_s=left, end_s=right, dt=dt, cpu=cpu, **rates,
                         other=other, added=b["added"],
                         left=b["left"], go_threads=b["go"], missed_at_edges=missed))
    require(aborted or sum(w["dt"] for w in rows) >= 49, "insufficient active coverage")
    return rows


def validate_flows(receipt):
    if "udpFlows" not in receipt:
        require("perFlow" not in receipt and "wrongClient" not in receipt, "missing flow count")
        return 1, receipt["maxGapMs"]
    count = receipt["udpFlows"]
    rows = receipt["perFlow"]
    require(type(count) is int and count in (1, 4, 8) and len(rows) == count and
            all(type(r["index"]) is int and r["index"] == i for i, r in enumerate(rows)),
            "invalid flow list")
    for key in FLOW_COUNTS:
        require(type(receipt[key]) is int and all(type(r[key]) is int and r[key] >= 0 for r in rows) and
                sum(r[key] for r in rows) == receipt[key], "unbalanced flow counters")
    # Swift rotates one burst of eight per socket. An interrupted group can
    # have a short prefix only on the next scheduled client.
    burst = receipt.get("burst", 8)
    require(type(burst) is int and burst == 8, "unexpected UDP burst")
    rounds, tail = divmod(receipt["sent"], count * burst)
    for r in rows:
        expected = rounds * burst + max(0, min(burst, tail - burst * r["index"]))
        require(r["sent"] == expected and r["sent"] + r["unsent"] == receipt["planned"] // count and
                r["received"] + r["lost"] == r["sent"] and
                r["received"] * receipt["payloadSize"] == r["verifiedBytes"] and
                0 <= r["wrongClient"] <= r["badPackets"] and
                all(type(r[k]) in (int, float) and 0 <= r[k] < math.inf
                    for k in ("maxGapMs", "setupRTTMs")), "invalid flow")
    return count, max(r["maxGapMs"] for r in rows)


def queue_delivery(metrics, arm, receipt, flows, channels):
    if arm != "queue":
        return not any(v for k, v in metrics.items() if k.startswith("queue_"))
    # Older SDKs have none of the pressure fields. If present, require a
    # complete receipt and account for every wait at the end of the run.
    if any(k.startswith("queue_pressure_") for k in metrics):
        counts = [metrics.get("queue_pressure_" + name) for name in
                  ("waits", "resumed", "expired", "cancelled", "rejected")]
        if (not channels or not all(type(c) is int and c >= 0 for c in counts)
                or counts[0] != counts[1] or any(counts[2:])):
            return False
    # The channel bridge sends each proof via its native TX. The earlier
    # ring admitted only the data that followed a single ordinary proof.
    expected = receipt["sent"] + (flows if channels else 0)
    if channels:
        if not (metrics["queue_stale"] == metrics["queue_disposed"] == 0 and
                metrics["queue_active"] == flows and metrics["queue_empty"] > 0 and
                0 < metrics["queue_peak"] <= min(128 * flows, 256) and metrics["queue_heads"] >= flows and
                metrics["peer_writes"] == expected):
            return False
    return (metrics["queue_heads"] + metrics["queue_queued"] == expected and
            metrics["queue_queued"] == metrics["queue_popped"] and metrics["queue_popped"] > 0 and
            metrics["queue_errors"] == 0)


GROUP_COUNTS = ("group_calls", "group_packets", "group_offered", "group_scalar")


def group_delivery(before, after, arm, variant, sent, flows):
    """The grouped SDK starts with a fresh process. Only queue arms use the hook."""
    grouped = variant in ("channels-group", "channels-wait-group")
    keys = {"group_enabled", *GROUP_COUNTS}
    if not grouped:
        require(not keys.intersection(before) and not keys.intersection(after), "unexpected group counters")
        return True
    enabled = arm == "queue"
    for snapshot in (before, after):
        require(snapshot.get("group_enabled") is enabled and all(
            type(snapshot.get(k)) is int and snapshot[k] >= 0 for k in GROUP_COUNTS),
            "missing or invalid group counters")
    require(not any(before[k] for k in GROUP_COUNTS), "group counters not reset")
    calls, packets, offered, scalar = (after[k] for k in GROUP_COUNTS)
    if not enabled:
        return not any((calls, packets, offered, scalar))
    # One ordinary proof per flow before the load, no resends of an accepted prefix.
    # Offered includes declined suffixes. Only accepted + scalar should balance.
    return (0 < packets <= offered <= sent and 2*calls <= offered <= 8*calls
            and scalar >= flows and packets + scalar == sent + flows)


def _report(directory, *, journal=None):
    require(re.fullmatch(r"s[0-9]+", directory.name), "expected numbered trial")
    r = json.loads((directory / "receipt.json").read_bytes())
    require(r.get("phase") == "loopback-udp" and r.get("disconnected") and r.get("udpStep") == "verified",
            "expected verified UDP and teardown")
    before, after = r["goBefore"], r["goAfter"]
    seconds = 60 if journal is None else r["sampleSeconds"]
    require((journal is None and "sampleSeconds" not in r) or
            (journal is not None and type(seconds) is int and seconds in (180,3600)),
            "use the long-run reporter for journaled transfers")
    with (directory / "provider.csv").open() as f:
        provider = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(f)]
    for key in ("pid", "generation"):
        require({row[key] for row in provider} == {before[key]} == {after[key]}, "provider changed")
    arm = r["goArm"]
    require(arm in ("stock", "p1", "p1gc50", "p1gc200", "local", "peer", "queue"), "unknown arm")
    require(before["arm"] == after["arm"] == arm, "policy mismatch")
    port = r.get("udpFixturePort", 18080)
    require(port in (443, 18080), "unexpected fixture port")
    a, b = before["metrics"], after["metrics"]
    for k in ("gomaxprocs", "gogc", "memory_limit_bytes"):
        require(a[k] == b[k], "Go settings changed")
    settings = (6 if arm in ("local", "stock") else 1, {"p1gc200": 200, "p1gc50": 50}.get(arm, 10))
    require((b["gomaxprocs"], b["gogc"]) == settings and b["memory_limit_bytes"] == 30 * MIB,
            "unexpected Go policy")
    for key in ("sent", "received", "unsent", "lost", "duplicates", "reordered",
                "badPackets", "verifiedBytes", "sendErrno", "receiveErrno"):
        require(type(r[key]) is int and r[key] >= 0, "invalid packet or error counter")
    require(r["planned"] == 4096 * seconds and r["payloadSize"] == 1280 and
            r["sent"] + r["unsent"] == r["planned"] and r["received"] + r["lost"] == r["sent"]
            and r["received"] * 1280 == r["verifiedBytes"], "invalid packet accounting")
    # Keep process CPU in full even when a thread disappears during a poll.
    # Mark both adjacent windows and fail the trial's attribution check.
    # Only an explicitly failed, unsent transfer may end before a full CPU poll.
    # Preserve the measured part, leaving unavailable CPU fields empty.
    aborted = r["stage"] == "failed" and r["unsent"] > 0 and r["sendErrno"] > 0
    rows = series(after["cpu"] if journal is None else journal, r["transferStartedAt"], r["lastBodyAt"],
                  keep_incomplete=True, aborted=aborted, channels="udpFlows" in r)
    for k in ("sent", "received"):
        counts = r[k + "By100ms"]
        require(len(counts) >= seconds*10 and all(type(n) is int and n >= 0 for n in counts)
                and sum(counts) == r[k], "invalid bin accounting")
        for w in rows:
            # Use only whole 100 ms bins contained in this CPU interval.
            left = math.ceil(w["start_s"] * 10)
            right = int(w["end_s"] * 10)
            w["first_bin"] = left
            w["bins"] = right - left
            w[k + "_in_bins"] = sum(counts[left:right])
            w[k + "_mbps"] = w[k + "_in_bins"] * 1280 * 8 / (w["bins"] * 100000)
    duration = sum(w["dt"] for w in rows)
    result = dict(trial=directory.name, arm=arm, port=port, p=b["gomaxprocs"], gogc=b["gogc"],
                  windows=len(rows), active_s=duration)
    for k in ("cpu", *ROLES, "other"):
        complete = rows and all(w[k] is not None for w in rows)
        result[k] = sum(w[k] * w["dt"] for w in rows) / duration if complete else None
        result[k + "_peak"] = max(w[k] for w in rows) if complete else None
    result.update(at_least_50=sum(w["cpu"] >= 50 for w in rows) if rows else None,
                  send_errno=r["sendErrno"], receive_errno=r["receiveErrno"],
                  peak_mib=max(x["footprint_bytes"] for x in provider) / MIB,
                  gc=b["gc_cycles"] - a["gc_cycles"],
                  gc_s=b["gc_cpu_seconds"] - a["gc_cpu_seconds"],
                  alloc_mib=(b["heap_allocated_total_bytes"] - a["heap_allocated_total_bytes"]) / MIB,
                  live_mib=b["heap_live_bytes"] / MIB, go_mib=b["runtime_memory_bytes"] / MIB)
    for k in ("sent", "received", "lost", "duplicates", "reordered", "unsent", "badPackets",
              "verifiedBytes", "seconds", "setupRTTMs", "maxGapMs", "maxSenderLagMs", "maxSendGapMs",
              "offeredMbps", "mbps", "exact", "rateOK"):
        require(isinstance(r[k], (int, float)), "invalid measurement")
        result[k] = r[k]
    for k in ("go_sys", "hev_sys"):
        result[k] = (sum(w[k] * w["dt"] for w in rows) / duration
                     if rows and all(w[k] is not None for w in rows) else None)
    for k in ("peer_attempts", "peer_success", "peer_writes"):
        result[k] = b.get(k)
        require(result[k] is None or isinstance(result[k], int), "invalid peer counter")
    flows, gap = validate_flows(r)
    result.update(flows=flows, max_flow_gap_ms=gap, wrong_client=r.get("wrongClient", 0))
    if arm in ("peer", "queue"):
        require(b["peer_success"] == b["peer_attempts"] == flows and
                b["peer_writes"] >= r["received"], "connected UDP path unproven")
    else:
        require(not b.get("peer_attempts") and not b.get("peer_writes"), "unexpected peer path")
    variant = directory / "hev.txt"
    result["hev_build"] = variant.read_text().strip() if variant.exists() else "unrecorded"
    require(result["hev_build"] in ("kit515", "r2", "drain", "queue-adapter", "until-empty", "channels",
                                    "channels-wait", "channels-group", "channels-wait-group", "unrecorded"),
            "unknown HEV variant")
    channels = result["hev_build"] in ("channels", "channels-wait", "channels-group", "channels-wait-group")
    require(channels == ("udpFlows" in r) == ("queue_active" in b), "incomplete channel identity")
    for k in ("queue_heads", "queue_queued", "queue_popped", "queue_errors", "queue_empty",
              "queue_stale", "queue_active", "queue_peak", "queue_disposed"):
        result[k] = b.get(k)
        require((not channels and result[k] is None) or (type(result[k]) is int and result[k] >= 0),
                "invalid queue counter")
    queue_ok = result["queue_ok"] = queue_delivery(b, arm, r, flows, channels)
    # A worker that exited since the preceding sample can leave CPU in
    # the process total with no matching thread delta. The channel builds
    # also promise kernel deltas for both roles. Older builds did not.
    result["partial_attribution"] = sum(
        bool(w["missed_at_edges"]) or
        (channels and (w["left"] > 0 or w["go_sys"] is None or w["hev_sys"] is None))
        for w in rows)
    group_ok = result["group_ok"] = group_delivery(a, b, arm, result["hev_build"], r["sent"], flows)
    for k in ("group_enabled", *GROUP_COUNTS):
        result[k] = b.get(k)
    result["passed"] = (duration >= seconds - 11 and queue_ok and group_ok and not result["partial_attribution"] and
                        not r["sendErrno"] and not r["receiveErrno"] and
                        r["stage"] == "complete" and r["exact"] and r["rateOK"]
                        and not any(r[k] for k in ("lost", "duplicates", "reordered", "unsent", "badPackets"))
                        and max(gap, r["maxGapMs"]) < 1000 and not result["wrong_client"]
                        and r["mbps"] >= 41.93 and not result["at_least_50"])
    # Never export peer details or fabricate per-socket results for old runs.
    clients = [dict(trial=directory.name, flow=i+1, flows=flows,
                    **{k: row[k] for k in FLOW_COUNTS + ("setupRTTMs", "maxGapMs")})
               for i, row in enumerate(r.get("perFlow", []))]
    return result, [dict(trial=directory.name, **w) for w in rows], clients


def summary(directory):
    result, windows, _ = _report(directory)
    return result, windows


def write(path, rows):
    if not rows:
        path.unlink(missing_ok=True)
        return
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("trials", type=Path, nargs="+")
    args = parser.parse_args()
    require(len({t.name for t in args.trials}) == len(args.trials), "duplicate trial")
    results, windows, flows = zip(*(_report(t) for t in args.trials))
    args.out.mkdir(exist_ok=True, parents=True)
    write(args.out / "iphone-udp.csv", results)
    write(args.out / "iphone-windows.csv", [w for trial in windows for w in trial])
    write(args.out / "iphone-flows.csv", [f for trial in flows for f in trial])
    if not all(r["passed"] for r in results):
        raise SystemExit("Delivery, speed or CPU target missed. See iphone-udp.csv.")


if __name__ == "__main__":
    main()
