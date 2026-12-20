"""Replay the captured 2025 post-load spike and distinguish persistent regressions."""
import csv
from pathlib import Path
import unittest

from report_release_peaks import assess, phase_cpu, valid_batch, OFFERED_BYTES_PER_SECOND


def captured():
    path = Path(__file__).with_name("fixtures") / "windows-2025-cool-49860400268.csv"
    with path.open(encoding="utf-8") as source:
        return [dict(offset=int(r["offset"]), seconds=int(r["elapsed_ms"])/1000,
                     payload_bytes=int(r["verified_bytes"]), cycles=int(r["tun_gc"]),
                     traffic=dict(running=True, download_available=True, download=int(r["download_bytes"])),
                     processes={p: dict(pid=i, cpu_seconds=int(r[p+"_us"])/1e6)
                                for i, p in enumerate(("xray", "tun2socks"), 1)})
                for r in csv.DictReader(source)]


def proxy_series(values):
    rows = []
    total = 0
    for i, value in enumerate([0, *values]):
        total += value
        rows.append(dict(offset=i, seconds=i, processes={"xray": dict(pid=1, cpu_seconds=total/100)}))
    return rows


class WindowsPeaks(unittest.TestCase):
    def test_idle_traffic_spike_after_2025_vpn_load(self):
        rows = captured()
        self.assertEqual(len(rows), 301)
        result = phase_cpu(rows, "vpn", "cool")
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["peak_end_s"], 196)
        self.assertAlmostEqual(result["width_s"], .985)
        self.assertEqual(result["at_least_50"], 1)
        self.assertAlmostEqual(result["peak_1s"], 79.31472, places=5)
        self.assertAlmostEqual(result["workers"]["tun2socks"], 68.21066, places=5)
        self.assertAlmostEqual(result["workers"]["xray"], 11.10406, places=5)
        self.assertAlmostEqual(result["peak_5s"], 24.0625)
        self.assertEqual(result["nearby_download_bytes"], 32_440_424)
        self.assertEqual(rows[197]["cycles"]-rows[195]["cycles"], 30)

    def test_no_assumption_about_other_traffic_on_missing_or_small_delta(self):
        for change in (None, 42):
            rows = captured()
            if change is None:
                rows[196]["traffic"] = None
            else:
                for i, row in enumerate(rows):
                    row["traffic"]["download"] = i*change
            self.assertEqual(phase_cpu(rows, "vpn", "cool")["status"], "review")

    def test_repeated_peak_in_idle_still_needs_review(self):
        rows = captured()
        for row in rows[250:]:
            row["processes"]["xray"]["cpu_seconds"] += .65
        self.assertEqual(phase_cpu(rows, "vpn", "cool")["status"], "review")

    def test_active_peak_is_not_excused_by_total_network_traffic(self):
        result = phase_cpu(captured(), "vpn", "load")
        self.assertEqual(result["status"], "review")
        self.assertNotIn("nearby_download_bytes", result)

    def test_six_seconds_not_hidden_by_hourly_percentile(self):
        result = phase_cpu(proxy_series([0]*3+[75]*6+[0]*3591), "proxy", "load")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["p99_1s"], 0)
        self.assertIn("sustained", result["flags"])
        self.assertEqual(result["longest_high_s"], 6)

    def test_boundaries_and_runaway(self):
        for peak, status in ((49, "ok"), (50, "review"), (101, "review"), (300, "block")):
            result = phase_cpu(proxy_series([0]*99+[peak]), "proxy", "load")
            self.assertEqual(result["status"], status)
        self.assertEqual(phase_cpu(proxy_series([50]*100), "proxy", "load")["status"], "block")
        self.assertEqual(phase_cpu(proxy_series([35]*100), "proxy", "load")["status"], "review")
        self.assertEqual(phase_cpu(proxy_series([0]*98+[50]*2), "proxy", "load")["status"], "block")
        rows = captured()
        for row in rows[196:]:
            row["processes"]["xray"]["cpu_seconds"] += 3
        self.assertEqual(phase_cpu(rows, "vpn", "cool")["status"], "block")

    def test_early_wake_uses_actual_batch_start(self):
        batch = dict(lag_ms=-15, finish_ms=16, durations_ms=[15, 15, 15, 31, 15])
        self.assertTrue(valid_batch(batch))
        self.assertFalse(valid_batch(dict(batch, lag_ms=0)))

    def test_false_low_cpu_from_incomplete_coverage_rejected(self):
        for change in ("missing", "timestamp", "reset", "restart"):
            rows = captured()
            if change == "missing":
                del rows[195]
            elif change == "timestamp":
                rows[196]["seconds"] += .9
            elif change == "reset":
                rows[196]["processes"]["xray"]["cpu_seconds"] = 0
            else:
                rows[196]["processes"]["tun2socks"]["pid"] += 3
            with self.assertRaises(ValueError):
                phase_cpu(rows, "vpn", "cool")

    def test_peak_policy_never_masks_delivery_failure_or_short_run(self):
        phases = {}
        for name, n in (("idle", 15), ("load", 3600), ("cool", 300), ("repeat", 180), ("final", 300)):
            phases[name] = dict(samples=proxy_series([25]*n), elapsed_s=n, verified_bytes=n*OFFERED_BYTES_PER_SECOND,
                                counter_bytes=n*OFFERED_BYTES_PER_SECOND, errors=[],
                                batches=[dict(durations_ms=[12]*5, finish_ms=20, lag_ms=0) for _ in range(n)])
        report = dict(passed=True, preflight=dict(ok=True), mode="proxy", phases=phases,
                      cleanup=dict(policy_filters=0, workers_remaining=[], proxy_restored=True))
        self.assertEqual(assess(report)["load"]["status"], "ok")
        phases["load"]["batches"][19]["finish_ms"] = 1000
        self.assertEqual(assess(report)["load"]["status"], "review")
        phases["load"]["verified_bytes"] -= 1
        with self.assertRaises(ValueError):
            assess(report)
        phases["load"]["verified_bytes"] += 1
        phases["load"]["samples"].pop()
        with self.assertRaises(ValueError):
            assess(report)


if __name__ == "__main__":
    unittest.main()
