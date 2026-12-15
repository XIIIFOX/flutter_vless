"""Report CPU shares for the development-only iOS UDP thread fixture."""
import argparse
import csv
import json
import math
import re
from pathlib import Path

MIB = 1024 ** 2
ROLES = ("go", "hev", "user", "system")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def series(samples, start, end, *, keep_incomplete=False):
    rows = []
    for a, b in zip(samples, samples[1:]):
        left, right = (s["uptime_ns"] / 1e9 - start for s in (a, b))
        require(right > left, "non-increasing clock")
        if left < 0 or right > end - start:
            continue
        dt = right - left
        require(4 <= dt <= 6, "missing watchdog interval")
        for sample in (a, b):
            require(sample["hev"] == 1 and sample["go"] > 0, "missing worker")
        missed = a["missed"] + b["missed"]
        require(keep_incomplete or not missed, "incomplete thread observation")
        rates = {k: (b[k + "_us"] - a[k + "_us"]) / (dt * 10000) for k in ROLES}
        require(min(rates.values()) >= 0, "counter regression")
        for role in ("go", "hev"):
            field = role + "_sys_us"
            require((field in a) == (field in b), "partial kernel counts")
            value = (b[field] - a[field]) / (dt * 10000) if field in a else None
            require(value is None or 0 <= value <= rates[role], "invalid kernel delta")
            rates[role + "_sys"] = value
        cpu = rates["user"] + rates["system"]
        rows.append(dict(start_s=left, end_s=right, dt=dt, cpu=cpu, **rates,
                         other=cpu - rates["go"] - rates["hev"], added=b["added"],
                         left=b["left"], go_threads=b["go"], missed_at_edges=missed))
    require(sum(w["dt"] for w in rows) >= 49, "insufficient active coverage")
    return rows


def summary(directory):
    require(re.fullmatch(r"s[0-9]+", directory.name), "expected numbered trial")
    r = json.loads((directory / "receipt.json").read_bytes())
    require(r.get("phase") == "loopback-udp" and r.get("disconnected") and r.get("udpStep") == "verified",
            "expected verified UDP and teardown")
    before, after = r["goBefore"], r["goAfter"]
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
    require(r["planned"] == 245760 and r["payloadSize"] == 1280 and
            r["sent"] + r["unsent"] == r["planned"] and r["received"] + r["lost"] == r["sent"]
            and r["received"] * 1280 == r["verifiedBytes"], "invalid packet accounting")
    # Keep process CPU in full even when a thread disappears during a poll.
    # Mark both adjacent windows and fail the trial's attribution check.
    rows = series(after["cpu"], r["transferStartedAt"], r["lastBodyAt"], keep_incomplete=True)
    for k in ("sent", "received"):
        counts = r[k + "By100ms"]
        require(len(counts) >= 600 and all(type(n) is int and n >= 0 for n in counts)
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
        result[k] = sum(w[k] * w["dt"] for w in rows) / duration
        result[k + "_peak"] = max(w[k] for w in rows)
    result.update(at_least_50=sum(w["cpu"] >= 50 for w in rows),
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
        result[k] = (sum(w[k] * w["dt"] for w in rows) / duration if rows[0][k] is not None else None)
    for k in ("peer_attempts", "peer_success", "peer_writes"):
        result[k] = b.get(k)
        require(result[k] is None or isinstance(result[k], int), "invalid peer counter")
    if arm in ("peer", "queue"):
        require(b["peer_success"] == b["peer_attempts"] == 1 and
                b["peer_writes"] >= r["received"], "connected UDP path unproven")
    else:
        require(not b.get("peer_attempts") and not b.get("peer_writes"), "unexpected peer path")
    variant = directory / "hev.txt"
    result["hev_build"] = variant.read_text().strip() if variant.exists() else "unrecorded"
    require(result["hev_build"] in ("kit515", "r2", "drain", "queue-adapter", "until-empty", "unrecorded"),
            "unknown HEV variant")
    for k in ("queue_heads", "queue_queued", "queue_popped", "queue_errors"):
        result[k] = b.get(k)
        require(result[k] is None or isinstance(result[k], int), "invalid queue counter")
    if arm == "queue":
        queue_ok = (b["queue_heads"] + b["queue_queued"] == r["sent"] and
                    b["queue_queued"] == b["queue_popped"] and b["queue_popped"] > 0 and
                    b["queue_errors"] == 0)
    else:
        queue_ok = not any(result[k] for k in result if k.startswith("queue_"))
    result["partial_attribution"] = sum(bool(w["missed_at_edges"]) for w in rows)
    result["passed"] = (queue_ok and not result["partial_attribution"] and
                        r["stage"] == "complete" and r["exact"] and r["rateOK"]
                        and not any(r[k] for k in ("lost", "duplicates", "reordered", "unsent", "badPackets"))
                        and r["mbps"] >= 41.93 and not result["at_least_50"])
    return result, [dict(trial=directory.name, **w) for w in rows]


def write(path, rows):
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
    results, windows = zip(*(summary(t) for t in args.trials))
    args.out.mkdir(exist_ok=True, parents=True)
    write(args.out / "iphone-udp.csv", results)
    write(args.out / "iphone-windows.csv", [w for trial in windows for w in trial])
    if not all(r["passed"] for r in results):
        raise SystemExit("Delivery, speed or CPU target missed. See iphone-udp.csv.")


if __name__ == "__main__":
    main()
