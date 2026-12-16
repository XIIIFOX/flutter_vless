"""Synthetic, offline checks for the compact Mac ABBA evidence."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from abba_context import context, loss_context, numeric, peak_context
from test_udp_abba import synthetic
from udp_abba import execute, MANIFEST, PLAN, SHARED


class ContextTests(unittest.TestCase):
    def test_two_campaigns_legacy_failed_arm_and_changed_control(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            root = Path(tmp)/"artifacts"
            for arch in ("arm64", "x86_64"):
                folder = root/arch
                folder.mkdir(parents=True)
                for name in (*SHARED, "channels", "host-control"):
                    (folder/name).write_text(arch+"\nprivate runner label\n")

                def invoke(leg, profile):
                    arm = leg.name.removeprefix("abba-")
                    return synthetic(leg, profile, (1+PLAN.index((arm, profile)))*300,
                                     spike=arch == "x86_64" and arm == "B1")

                result = execute(folder, invoke)
                del result["contrasts"]
                if arch == "x86_64":
                    del result["arms"][1]["receipt"]  # retained clocks after another gate failed
                (folder/MANIFEST).write_text(json.dumps(result))
            summary = context(root)
            self.assertTrue(numeric(summary))
            self.assertFalse(numeric({"unexpected": [123, "runner label"]}))
            self.assertTrue(summary["arm64"]["passed"])
            intel = summary["x86_64"]
            self.assertFalse(intel["passed"])
            self.assertFalse(intel["arms"]["B1"]["receipt"])
            self.assertEqual(intel["arms"]["B1"]["ge50"], 1)
            self.assertAlmostEqual(intel["descriptive_deltas"]["B1-A1"]["peak_pct"], 10)
            self.assertNotIn("private runner label", json.dumps(summary, allow_nan=False))
            (folder/"fanout-abba-B1-spike-control.log").write_text("replaced")
            with self.assertRaisesRegex(ValueError, "hash"):
                context(root)

    def test_subsecond_tail_stays_in_peak(self):
        full = dict(dt=1, cpu_pct=22, end_s=180)
        edge = dict(dt=.002631, end_s=180.002631, cpu_pct=81.65, received=80, work_samples=0,
                    cycles=0, guard_waits=0, spill_sent=0, reader_ms=0)
        result = peak_context([full, edge], [dict(seconds=5, cpu_pct=14), dict(edge, seconds=edge["dt"])])
        self.assertAlmostEqual(result["peak_ms"], 2.631)
        self.assertEqual((result["ge50"], result["peak_pct"], result["peak_host_samples"]), (1, 81.65, 0))
        self.assertEqual((result["peak_ge900ms_pct"], result["peak_ge4s_pct"]), (22, 14))

    def test_first_missing_bin_and_loss_boundary(self):
        t = dict(sent_by_100ms=[4, 4], received_by_100ms=[3, 3], sent=8, received=6, first_missing=4,
                 last_missing=5, missing_ranges=1, control_packets=1)
        path = dict(xray={"outbound>>>loopback>>>traffic>>>downlink": 6*1280,
                          "inbound>>>hev>>>traffic>>>downlink": 6*1290}, matched_egress=True,
                    hev_packets=7, udp_full_buffer_delta=2, matches_missing_ids=True)
        g = dict(queue_queued=4, queue_popped=4, spill_sent=1, spill_seen=1, spill_pending=0)
        loss = loss_context(t, path, 6, g, [(.09, .12)])
        self.assertEqual(loss["send_bin_span_s"], (.1, .2))
        self.assertAlmostEqual(loss["late_tick_overlap_ms"], 20)
        self.assertTrue(loss["matched_after_read"])
        self.assertFalse(loss_context(t, path, 7, g, [])["matched_after_read"])


if __name__ == "__main__":
    unittest.main()
