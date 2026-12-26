"""Numerical, test-only boundaries between the Xray counter and Wintun."""

import ctypes
import json
import time


NORMAL_HASHES = {
    "trace": "8e6cb9b6234d5d90d19ef25a33b9732bf4934ffa6540eb56c325227c402c4c78",
    "trace-small": "44ee636940a7380cd25cc29c47edb7e604b2908d5ab7026ccdefb05002624826",
}
PROBE_HASH = "45006cacc0b9e6a8bee9bae0deacdae5d62560d2ed92c9a6c5df45e76f16e918"
HASHES = {**NORMAL_HASHES, "probe": PROBE_HASH}
FORWARD = ("socks_read", "socks_decoded", "gvisor_write", "gvisor_ok", "io_write", "wg_write", "ring_sent")
ERRORS = ("decode_error", "nat_drop", "gvisor_error", "io_error", "ring_overflow", "ring_error")


def clock_pair(start):
    """Relate a monotonic test epoch to UTC. Do not schedule from wall time."""
    read = ctypes.WinDLL("kernel32").GetSystemTimePreciseAsFileTime
    read.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
    read.restype = None
    stamp = ctypes.c_uint64()
    samples = []
    for _ in range(8):
        begin = time.perf_counter()
        read(ctypes.byref(stamp))
        end = time.perf_counter()
        samples.append((end - begin, (stamp.value - 116444736000000000) * 100, (begin + end) / 2))
    span, utc, midpoint = min(samples)
    return dict(utc_ns=utc, elapsed_s=midpoint - start, span_us=span * 1e6,
                start_utc_ns=utc - round((midpoint - start) * 1e9))


def validate(snapshot):
    if snapshot.get("version") != 1 or snapshot.get("truncated") is not False:
        raise ValueError("Missing or incomplete worker event trace")
    keys = set(FORWARD + ERRORS)
    for group in ("counts", "sentinels", "ranges"):
        if set(snapshot[group]) != keys:
            raise ValueError("Unexpected trace stages")
    for name in keys:
        count, markers = snapshot["counts"][name], snapshot["sentinels"][name]
        if type(count) is not int or count < 0 or type(markers) is not int or not 0 <= markers <= 7:
            raise ValueError("Invalid trace counter")
        ranges = snapshot["ranges"][name] or []
        if len(ranges) > 128 or any(type(a) is not int or type(b) is not int or
                                    not 0 <= a < b <= 14745600 for a, b in ranges):
            raise ValueError("Invalid trace range")
        if name in ERRORS and sum(b - a for a, b in ranges) != count:
            raise ValueError("Drop IDs do not agree with the trace count")
    if any(snapshot["sentinels"][k] != 7 for k in FORWARD) or any(
            snapshot["sentinels"][k] for k in ERRORS):
        raise ValueError("Missing tunnel challenge at a worker stage")
    return snapshot


def last_snapshot(path):
    # Native writer and observer are independent. Ignore only a trailing
    # partial line and wait for the final successful challenge in the ring.
    deadline = time.perf_counter() + 2
    while True:
        if path.is_file():
            with path.open("rb") as source:
                end = source.seek(0, 2)
                source.seek(max(0, end - 256 * 1024))
                lines = source.read().split(b"\n")
            if len(lines) >= 2 and lines[-2]:
                row = json.loads(lines[-2])
                if all(row["sentinels"][k] == 7 for k in ("ring_sent", "gvisor_ok")):
                    return validate(row)
        if time.perf_counter() >= deadline:
            raise AssertionError("Missing final tun2socks trace")
        time.sleep(0.05)


def exact(report):
    trace = validate(report["trace"])
    return (all(trace["counts"][key] == report["planned"] for key in FORWARD)
            and all(trace["counts"][key] == 0 for key in ERRORS))


def boundaries(report):
    """Keep signed differences. A stage counter alone cannot identify dropped IDs."""
    snapshot = validate(report["trace"])
    stages = {"sent": report["sent"], "origin": report["origin_packets"],
              **{name: snapshot["counts"][name] for name in FORWARD},
              "verified": report["verified"]}
    names = list(stages)
    differences = {a + "_to_" + b: stages[a] - stages[b] for a, b in zip(names, names[1:])}
    lost = report["first_lost_ranges"]
    total = report["sent"] - report["verified"]
    # The receiver records only the first 64 ranges. Require the complete
    # set, a single loss boundary and no duplicates before matching IDs.
    matched = (total > 0 and not report["duplicates"] and not report["corrupt"]
               and not report["reordered"] and sum(b - a for a, b in lost) == total
               and all(0 <= a < b <= report["sent"] for a, b in lost)
               and all(b < c for (_, b), (c, _) in zip(lost, lost[1:]))
               and lost == snapshot["ranges"]["ring_overflow"]
               and differences["wg_write_to_ring_sent"] == total
               and all(n == 0 for k, n in differences.items() if k != "wg_write_to_ring_sent")
               and not any(snapshot["counts"][k] for k in ERRORS if k not in ("io_error", "ring_overflow")))
    return dict(**differences, overflow_matches_missing=matched)
