"""Recheck a Windows UDP receipt and align CPU events with independent counters.

Run on an extracted udp-r2-results.json from a native-reader job. No Windows
APIs, processes, network access, or raw traffic are needed for this replay.
"""

import argparse
import json
import math
from pathlib import Path
import statistics

import release_ipv6_udp as udp

WORKERS = ("xray.exe", "tun2socks.exe")
IP_BYTES = udp.SIZE + 40 + 8  # unfragmented IPv6 and UDP headers
MIB = 2 ** 20


def check_receipt(data):
    """Keep negative results. Refuse inconsistent or incomplete measurements."""
    check = udp.require
    seconds = data["seconds"]
    check(data["reader"] == "native" and data["schedule"] == "sweep"
          and data["tag"] == udp.published.TAG and data["sink_mib"] in (2, 8)
          and data["live_sha256"] == udp.worker_hashes(data.get("tun_build", "published")),
          "Unexpected worker or workload")
    samples = data["samples"]
    check(len(samples) == seconds + 1 and seconds >= 5 and seconds % 5 == 0,
          "Missing one-second samples")
    for key, result in udp.summarize(samples, seconds).items():
        check(result == data[key], "Inconsistent CPU or memory field " + key)
    planned, sent, received = data["planned"], data["sent"], data["verified"]
    check(planned == seconds * udp.RATE and 0 <= received <= sent <= planned
          and data["unsent"] == planned - sent and data["sent_missing"] == sent - received
          and data["verified_bytes"] == received * udp.SIZE
          and data["origin_packets"] == udp.origin_packets(*data["origin_bytes"], sent, received),
          "Inconsistent datagram ledger")
    for name, total in (("sent_100ms", sent), ("received_100ms", received)):
        bins = data[name]
        check(len(bins) == (seconds + 2) * 10 and sum(bins) == total
              and all(type(v) is int and v >= 0 for v in bins), "Inconsistent 100 ms totals")
    check(all(0 <= a["verified"] <= b["verified"] <= received for a, b in zip(samples, samples[1:])),
          "Invalid receiver progress")
    check(data["max_queued_bytes"] == max(s["queue"]["bytes"] for s in samples)
          and data["full_queue_samples"] == sum(s["queue"]["full"] for s in samples),
          "Inconsistent receiver queue")
    check(data["measurement_s"] == max(seconds, data["last_verified_s"])
          and math.isclose(data["mbps"], received * udp.SIZE * 8 / data["measurement_s"] / 1e6)
          and data["timing"] == udp.timing(data) and data["review"] == udp.review(data)
          and udp.delivery_passes(data) == data["delivery_success"] and udp.passes(data) == data["success"],
          "Inconsistent timing or verdict")


def delta(a, b, name, key):
    return b[name][key] - a[name][key]


def window(a, b):
    """The socket, IP interface and managed counters are sampled independently."""
    width = b["elapsed"] - a["elapsed"]
    verified = b["verified"] - a["verified"]
    row = dict(width_s=width, packets=verified, mbps=verified * udp.SIZE * 8 / width / 1e6)
    for label, worker in zip(("xray", "tun"), WORKERS):
        for field in ("cpu", "user", "system"):
            row[label + "_" + field] = 100 * delta(a, b, worker, field) / width
        row[label + "_cycles"] = delta(a, b, worker, "cycles")
        row[label + "_private_mib"] = b[worker]["private"] / MIB
        row[label + "_rss_mib"] = b[worker]["rss"] / MIB
    row["cpu"] = row["xray_cpu"] + row["tun_cpu"]
    # A positive residual is an observation, not an attribution. A backlog
    # shifts counts across a boundary. Check the surrounding window as well.
    row["wintun_rx_residual"] = row["wintun_packet_residual"] = row["wintun_tx"] = None
    if a["wintun"] and b["wintun"]:
        row["wintun_rx_residual"] = delta(a, b, "wintun", "bytes_recv") - IP_BYTES * verified
        row["wintun_packet_residual"] = delta(a, b, "wintun", "packets_recv") - verified
        row["wintun_tx"] = delta(a, b, "wintun", "bytes_sent")
    for family in ("tcp4", "tcp6"):
        for key in ("in", "out", "retransmit"):
            row[family + "_" + key] = delta(a, b, family, key) % 2**32
    row["managed_download"] = row["managed_ticks"] = None
    if all(s.get("managed") and s["managed"]["download_available"] for s in (a, b)):
        ticks = delta(a, b, "managed", "tick")
        if ticks > 0:
            row.update(managed_ticks=ticks, managed_download=delta(a, b, "managed", "download"))
    return row


def peer_windows(data):
    """Compare sent and verified totals on a common 100 ms grid.

    The difference includes in-flight packets and any earlier losses. It is
    neither a latency measurement nor a direct reading of a driver queue.
    Record the starting difference so an earlier loss stays distinguishable
    from a temporary backlog during the next independent side reply.
    """
    replies = data.get("side_replies", [])
    if not replies:
        return []
    udp.require(data.get("delayed_reads") and udp.udp_side_flow.complete(
                    replies, data["seconds"], data.get("tun_build")),
                "Incomplete side replies")
    pending = [0]
    for sent, received in zip(data["sent_100ms"], data["received_100ms"]):
        pending.append(pending[-1] + sent - received)
    result = []
    for i, reply in enumerate(replies):
        start = math.floor(reply["sent_s"] * 10)
        read = math.ceil(reply["read_s"] * 10)
        end = read + 10
        udp.require(end < len(pending), "Missing post-read samples")
        peak = max(range(start, end + 1), key=pending.__getitem__)
        result.append(dict(**reply, wave=1 + i // len(udp.udp_side_flow.PLAN),
                           before=pending[start], peak=pending[peak], peak_s=peak / 10,
                           at_read=pending[read], after_1s=pending[end]))
    return result


def inspect(data):
    check_receipt(data)
    samples, seconds = data["samples"], data["seconds"]
    rows = []
    for i, (a, b) in enumerate(zip(samples, samples[1:]), 1):
        rows.append(dict(second=i, queue_bytes=b["queue"]["bytes"], full=b["queue"]["full"],
                         sample_ms=b["sample_ms"], **window(a, b)))
    peak = max(rows, key=lambda row: row["cpu"])
    cycles = max(rows, key=lambda row: row["tun_cycles"])
    tcp = max(rows, key=lambda row: row["tcp4_in"])
    middle = statistics.median(row["tun_cycles"] for row in rows)
    udp.require(middle > 0, "No independent worker cycle counter")
    centers = {peak["second"], cycles["second"], tcp["second"], math.ceil(data["max_gap_end_s"]),
               max(rows, key=lambda row: row["queue_bytes"])["second"]}
    centers.update(row["second"] for row in rows if row["full"] or row["cpu"] >= 50)
    centers.update(1 + start // udp.RATE for start, _ in data["first_lost_ranges"])
    selected = {i for center in centers for i in range(center - 2, center + 3)}
    events = [row for row in rows if row["second"] in selected]
    blocks = [window(samples[n], samples[n + 5]) for n in range(0, seconds, 5)]
    minutes = []
    for lo in range(0, seconds, 60):
        hi = min(lo + 60, seconds)
        section = rows[lo:hi]
        minutes.append(dict(start=lo, end=hi, peak_cpu=max(r["cpu"] for r in section),
                            max_queue=max(r["queue_bytes"] for r in section),
                            **window(samples[lo], samples[hi])))
    def private(lo, hi):
        return statistics.median(sum(s[k]["private"] for k in WORKERS) for s in samples[lo:hi]) / MIB

    idle = data["interface_start"]["flutter_vless_tun"]
    final = data["interface_end"]["flutter_vless_tun"]
    overall = dict(
        peak_second=peak["second"], cycles_peak_second=cycles["second"], tcp4_peak_second=tcp["second"],
        tun_median_cycles=middle, tun_cycles_at_peak_ratio=peak["tun_cycles"] / middle,
        tun_median_cycles_per_packet=middle / udp.RATE, tcp4_median=statistics.median(r["tcp4_in"] for r in rows),
        tcp4_at_peak=peak["tcp4_in"], wintun_residual_at_peak=peak["wintun_rx_residual"],
        cpu_5s_p99=sorted(b["cpu"] for b in blocks)[math.ceil(len(blocks) * .99) - 1],
        min_5s_mbps=min(b["mbps"] for b in blocks), max_sample_ms=max(r["sample_ms"] for r in rows),
        max_queue_pct=data["max_queued_bytes"] * 100 / data["sink_bytes"],
        missing_interface_samples=sum(not r["wintun"] for r in samples),
        other_managed_bytes=data["tunnel_bytes"] - (data["origin_bytes"][2] - data["origin_bytes"][1]),
        **{name: final[name] - idle[name] for name in ("errin", "errout", "dropin", "dropout")})
    for name, worker in zip(("xray", "tun"), WORKERS):
        overall[name + "_cpu"] = 100 * delta(samples[0], samples[-1], worker, "cpu") / (
            samples[-1]["elapsed"] - samples[0]["elapsed"])
    if seconds == 3600:
        overall.update(private_10_20_mib=private(600, 1200), private_50_60_mib=private(3000, 3600))
    result = dict(summary=overall, minutes=minutes, events=events)
    if data.get("delayed_reads"):
        result["peers"] = peer_windows(data)
    if data.get("tun_build") in udp.tun_trace.HASHES:
        result["boundaries"] = udp.tun_trace.boundaries(data)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(json.loads(args.receipt.read_bytes())), indent=2, allow_nan=False))
