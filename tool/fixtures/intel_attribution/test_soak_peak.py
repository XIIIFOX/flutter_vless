"""Peak controls are descriptive. A slow host never buys a pass."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from soak_peak import METRICS, annotate, compare, report
from test_udp_soak import fixture
from udp_soak import report as receipt
from udp_video import measure


def tick(n, **changes):
    values = dict.fromkeys(METRICS, 0)
    values.update(sample=n, dt=1, start_s=n-1, end_s=n, state="transfer", cpu_pct=20, cycles=0,
                  reader_context="steady", guard_ns=0, guard_resumed=0, spill_pending=0, spill_seen=0,
                  work_samples=4, sent=4096, received=4096, socket_us=300, hash_us=400, packets_per_read=6)
    return dict(values, **changes)


class PeakTests(unittest.TestCase):
    def test_matched_controls_do_not_normalize_gate(self):
        data = [tick(60), tick(61), tick(62, received=3900), tick(63, sent=4200),
                tick(64, reader_context="after"), tick(65, spill_sent=1), tick(66, guard_waits=1),
                tick(67, cycles=1), tick(68, socket_us=110), tick(69, hash_us=840),
                tick(70, cpu_pct=50.0021444545, packets_per_read=2), tick(71, work_samples=2)]
        result = compare(data)
        self.assertEqual(result["sample"], 70)
        self.assertTrue(result["cpu_failed"])
        self.assertAlmostEqual(result["signed_margin_us"], 21.444545)
        self.assertEqual(result["quiet"]["n"], 5)
        self.assertEqual(result["matched_controls"]["n"], 1)
        self.assertEqual(result["matched_controls"]["median"]["cpu_pct"], 20)
        data[-2].update(cpu_pct=50, hash_us=5000, socket_us=4000)
        self.assertTrue(compare(data)["cpu_failed"])
        self.assertEqual(compare(data)["matched_controls"], {"n": 0})

    def test_no_forced_match_for_terminal_fragment(self):
        result = compare([tick(80), tick(81), tick(82, state="end", dt=.002, cpu_pct=80)])
        self.assertEqual(result["sample"], 82)
        self.assertEqual(result["quiet"], {"n": 0})
        self.assertEqual(result["cpu_pct"], 80)

    def test_late_tick_intersections_and_counter_reset(self):
        keys = ("read8_calls", "group_scalar", "mb_one", "mb_eight_plus", "queue_empty")
        data = [tick(1, read8_packets=4096)]
        a, b = [dict(time=t, go=dict.fromkeys(keys, t*1024)) for t in (1, 2)]
        controls = [dict(kind="late_tick", due=.95, to=1.05), dict(kind="late_tick", due=1.98, to=2.1)]
        annotate(data, [a, b], controls)
        self.assertAlmostEqual(data[0]["late_overlap_ms"], 70)
        self.assertEqual(data[0]["packets_per_read"], 4)
        b["go"]["mb_one"] = 0
        with self.assertRaisesRegex(ValueError, "counter reset"):
            annotate(data, [a, b], controls)

    def test_raw_log_reproduction_and_hash(self):
        profile = "credit-pilot-ipv4"
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), patch.dict(
                os.environ, dict(FV_UDP_CHANNELS="true", FV_SENDER_TRACE="true", FV_SENDER_SLICES="true",
                                 FV_QUEUE_RELIEF=profile), clear=True):
            folder = Path(tmp)
            fixture(folder)
            (folder/"runner.txt").write_text("arm64\n")
            self.assertTrue(measure(folder, False, drain=True, recovery=True))
            self.assertTrue(receipt(folder, profile))
            self.assertAlmostEqual(report(folder)["cpu_pct"], 45)
            with (folder/"fanout-video-ipv4-guard.log").open("a") as out:
                out.write("\n")
            with self.assertRaisesRegex(ValueError, "hash"):
                report(folder)


if __name__ == "__main__":
    unittest.main()
