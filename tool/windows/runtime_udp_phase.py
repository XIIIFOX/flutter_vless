"""Phase diagnostics for Windows Wintun UDP experiments.

Move 8-packet groups across all offsets within their nominal 1/512 s
period. CPU, delivery and catch-up limits belong to the unchanged fixture.
This module is pure timing arithmetic and starts no timers or threads.
"""
import math
import statistics

RATE, BURST, SECONDS = 4096, 8, 60
GROUPS_PER_SECOND = RATE // BURST
QUARTER = GROUPS_PER_SECOND // 4
EDGE = QUARTER * 3 // 4
# Compare the same groups on A and B. These bins include 65 groups per
# side per second. A fixed scheduling lag cancels in the difference.
NOMINAL_DELTA_MS = 1000 * (EDGE + QUARTER) / (GROUPS_PER_SECOND * 2 * QUARTER)
TOLERANCE_MS = 0.4
ABBA = "ABBA"
BLOCK_SECONDS = 5
ABBA_SECONDS = 180
ABBA_PROFILES = ("checkpointabba-ipv6", "portableclient2abba-ipv6")
SWEEP = "SWEEP"
SWEEP_SECONDS = 3600
SWEEP_PROFILES = ("portable60sweep-ipv6", "checkpoint60sweep-ipv6")
MODES = {**dict.fromkeys(ABBA_PROFILES, ABBA), **dict.fromkeys(SWEEP_PROFILES, SWEEP)}
LENGTH = {ABBA: ABBA_SECONDS, SWEEP: SWEEP_SECONDS}


def _triangle(group):
    return QUARTER - abs((group + QUARTER) % GROUPS_PER_SECOND - 2 * QUARTER)


def deadline(base, arm):
    """Seconds from the trial epoch, before the normal catch-up bound."""
    if arm == ABBA:
        arm = ABBA[base // (BLOCK_SECONDS * RATE) % len(ABBA)]
    elif arm == SWEEP:
        arm = "B"
    if arm not in ("A", "B") or base < 0 or base % BURST:
        raise ValueError("Invalid phase arm or unaligned UDP group")
    nominal = base / RATE
    if arm == "A":
        return nominal
    # Positions 0, 128, 256, 384, 512 map to 0, +1/2, 0, -1/2, 0
    # of one period. The narrowest spacing is 255/256 of a period.
    return nominal + _triangle(base // BURST) / (GROUPS_PER_SECOND * 2 * QUARTER)


def summarize(start, completed, arm):
    """Verify the actual phase of each group's first sendto return.

    Gaps are not filtered out. A suppressed or missing shift is inconclusive,
    even if CPU readings happen to meet the separate acceptance threshold.
    """
    if arm in LENGTH:
        return summarize_windows(start, completed, arm)
    if arm not in ("A", "B") or completed is None:
        raise ValueError("Phase summary needs an arm and sendto timestamps")
    target = NOMINAL_DELTA_MS if arm == "B" else 0.0
    result = dict(arm=arm, clock="first sendto return per group", observed=False,
                  packets=len(completed), target_delta_ms=target, delta_ms=None,
                  tolerance_ms=TOLERANCE_MS, seconds_in_band=0, per_second_ms=[])
    if len(completed) != SECONDS * RATE:
        return result
    previous = start
    for stamp in completed:
        if not math.isfinite(stamp) or not math.isfinite(previous) or stamp < previous:
            raise ValueError("Invalid UDP completion timestamp")
        previous = stamp

    for second in range(SECONDS):
        delta = second_delta(start, completed, second)
        result["per_second_ms"].append(delta)
        result["seconds_in_band"] += abs(delta - target) <= TOLERANCE_MS

    result["delta_ms"] = statistics.median(result["per_second_ms"])
    # Require the expected effect in at least 80% of all seconds.
    result["observed"] = result["seconds_in_band"] * 5 >= SECONDS * 4
    return result


def second_delta(start, completed, second):
    high, low = [], []
    for i in range(GROUPS_PER_SECOND):
        point = _triangle(i)
        if abs(point) < EDGE:
            continue
        base = second * RATE + i * BURST
        offset_ms = (completed[base] - start - base / RATE) * 1000
        (high if point > 0 else low).append(offset_ms)
    return statistics.median(high) - statistics.median(low)


def summarize_windows(start, completed, mode):
    """Same first-sendto observations as A/B. Work here happens after drain."""
    if completed is None or len(completed) > LENGTH[mode] * RATE:
        raise ValueError("Missing or oversized phase trace")
    previous = start
    for stamp in completed:
        if not math.isfinite(stamp) or not math.isfinite(previous) or stamp < previous:
            raise ValueError("Invalid UDP completion timestamp")
        previous = stamp
    rows = []
    for i in range(LENGTH[mode] // BLOCK_SECONDS):
        begin = i * BLOCK_SECONDS
        end = begin + BLOCK_SECONDS
        # A partial last window remains visible and cannot pass.
        completed_s = min(end, len(completed) // RATE)
        deltas = [second_delta(start, completed, s) for s in range(begin, completed_s)]
        first = completed[begin * RATE:end * RATE:BURST]
        # Circular concentration at 512 Hz. Perfectly periodic starts give
        # one. A uniform spread gives zero. This is diagnostic, not a gate.
        angle = math.tau * GROUPS_PER_SECOND
        concentration = (math.hypot(sum(math.cos((t-start)*angle) for t in first),
                                    sum(math.sin((t-start)*angle) for t in first)) / len(first)
                         if len(first) else None)
        rows.append(dict(arm="B" if mode == SWEEP else ABBA[i % 4], delta_ms=deltas, groups=len(first),
                         concentration=concentration))
    result = dict(arm=mode, clock="first sendto return per group", packets=len(completed),
                  target_b_ms=NOMINAL_DELTA_MS, tolerance_ms=TOLERANCE_MS, windows=rows)
    result["observed"] = observed(result, len(completed), mode)
    return result


def complete_record(result, sent, mode):
    """Verify coverage against *actual* sends, retaining unsuccessful pilots."""
    if not (mode in LENGTH and isinstance(result, dict) and result.get("arm") == mode and
            result.get("clock") == "first sendto return per group" and
            type(sent) is int and 0 <= sent <= RATE * LENGTH[mode] and result.get("packets") == sent and
            result.get("target_b_ms") == NOMINAL_DELTA_MS and result.get("tolerance_ms") == TOLERANCE_MS
            and isinstance(result.get("windows"), list) and len(result["windows"]) == LENGTH[mode] // BLOCK_SECONDS):
        return False
    for i, row in enumerate(result["windows"]):
        if not isinstance(row, dict):
            return False
        arm = "B" if mode == SWEEP else ABBA[i % 4]
        n = max(0, min(sent - i * BLOCK_SECONDS * RATE, BLOCK_SECONDS * RATE))
        values, c = row.get("delta_ms"), row.get("concentration")
        if not (row.get("arm") == arm and row.get("groups") == (n + BURST - 1) // BURST
                and ((type(c) in (float, int) and 0 <= c <= 1 + 1e-12) if n else c is None)
                and isinstance(values, list) and len(values) == n // RATE
                and all(type(d) in (float, int) and math.isfinite(d) for d in values)):
            return False
    return True


def seconds_in_band(row):
    target = NOMINAL_DELTA_MS if row["arm"] == "B" else 0
    return sum(abs(d - target) <= TOLERANCE_MS for d in row["delta_ms"])


def observed(result, sent, mode):
    """Require the shift in at least four seconds of every nominal 5 s window."""
    return (complete_record(result, sent, mode) and sent == RATE * LENGTH[mode]
            and all(seconds_in_band(row) >= 4 for row in result["windows"]))
