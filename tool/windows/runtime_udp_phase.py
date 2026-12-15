"""Phase diagnostic for the 60 s Windows Wintun UDP experiment.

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


def _triangle(group):
    return QUARTER - abs((group + QUARTER) % GROUPS_PER_SECOND - 2 * QUARTER)


def deadline(base, arm):
    """Seconds from the trial epoch, before the normal catch-up bound."""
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
        high, low = [], []
        for i in range(GROUPS_PER_SECOND):
            point = _triangle(i)
            if abs(point) < EDGE:
                continue
            base = second * RATE + i * BURST
            offset_ms = (completed[base] - start - base / RATE) * 1000
            (high if point > 0 else low).append(offset_ms)
        delta = statistics.median(high) - statistics.median(low)
        result["per_second_ms"].append(delta)
        result["seconds_in_band"] += abs(delta - target) <= TOLERANCE_MS

    result["delta_ms"] = statistics.median(result["per_second_ms"])
    # Require the expected effect in at least 80% of all seconds.
    result["observed"] = result["seconds_in_band"] * 5 >= SECONDS * 4
    return result
