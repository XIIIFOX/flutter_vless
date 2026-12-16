"""Cross-check new probe fields without replacing any Wintun gate."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

import report_udp_sender as sender
from test_report_udp_sustained import controlled, traced


def measured(*, hour=False):
    if hour:
        d = traced(seconds=3600)
        d.update(udp_duration="checkpoint60sweep-ipv6", phase_arm="SWEEP")
        d["concurrent"]["tcp_phases"] = True
        value = sender.phase.NOMINAL_DELTA_MS
        d["udp"].update(clock_groups=32, max_recovery_rate=2, phase=dict(
            arm="SWEEP", clock="first sendto return per group", observed=True,
            packets=14745600, target_b_ms=value, tolerance_ms=.4, windows=[
                dict(arm="B", groups=2560, delta_ms=[value]*5, concentration=0.) for _ in range(720)]))
        d["udp"]["checks"]["phase_observed"] = True
    else:
        d = controlled()
    u = d["udp"]
    seconds = d["load_minutes"] * 60
    u["timeline"].update(sender_clock="sendto return", sender_pauses=[
        dict(first_id_after_gap=17, gap_ms=100., resumed_ms=110., group_late_ms=.15,
             recovery_hold_ms=0., before_send_ms=12., send_call_ms=88., readiness_waits=1)],
        receiver_pauses=[dict(first_id_after_gap=17, gap_ms=85., resumed_ms=95.)])
    u["max_verification_gap_ms"] = 85.
    u["sender_probe"] = dict(mode="send-first", timeout_ms=500., readiness_waits=2,
                              independent_timer=dict(period_ms=10., minimum_lateness_ms=10., covered=True,
                                first_ms=-200., last_ms=seconds*1000+2300., process_cpu_s=.08,
                                ticks=90*seconds, overruns=[dict(due_ms=-15., resumed_ms=12.),
                                                            dict(due_ms=35., resumed_ms=102.),
                                                            dict(due_ms=1100., resumed_ms=1140.)]))
    u["checks"]["timer_coverage"] = True
    d["passed"] = sender.sustained.load.assess(d, seconds)
    return d


def rows(d, **kwargs):
    return sender.rows(d, "7", "windows-2025", **kwargs)


class Reporting(unittest.TestCase):
    def test_complete_replay_preserves_success_and_coincident_evidence(self):
        d = measured(hour=True)
        results, pauses, timer = rows(d)
        summary, = results
        self.assertTrue(summary["passed"])
        self.assertEqual(summary["phase_windows"], 720)
        self.assertEqual(summary["failed_windows"], 0)
        self.assertEqual(summary["mid_group"], 1)
        self.assertEqual(summary["waits"], 2)
        self.assertEqual(summary["with_late_timer"], 1)
        self.assertEqual(summary["sink_lead_ge_10_ms"], 1)
        self.assertEqual(len(timer), 3)
        self.assertEqual(pauses[0]["timer_overlap_ms"], 69.)
        self.assertEqual(pauses[0]["sink_overlap_ms"], 85.)
        self.assertEqual(pauses[0]["sink_lead_ms"], 15.)
        d["udp"]["phase"]["windows"][0]["delta_ms"][:2] = [0., 0.]
        d["udp"]["checks"]["phase_observed"] = d["udp"]["phase"]["observed"] = False
        d["passed"] = sender.sustained.load.assess(d, 3600)
        summary, pauses, _ = rows(d)
        self.assertFalse(summary[0]["passed"])
        self.assertEqual(summary[0]["failed_windows"], 1)
        self.assertFalse(pauses[0]["confirmed"])

    def test_missing_probe_requires_explicit_legacy_control(self):
        d = measured()
        u = d["udp"]
        with self.assertRaises(ValueError):
            rows(d, legacy=True)
        del u["sender_probe"]
        with self.assertRaises(ValueError):
            rows(d)
        del u["checks"]["timer_coverage"]
        with self.assertRaises(ValueError):
            rows(d)
        with self.assertRaises(ValueError):
            rows(d, legacy=True)
        for key in sender.DETAIL:
            del u["timeline"]["sender_pauses"][0][key]
        summary, pauses, late = rows(d, legacy=True)
        self.assertIsNone(pauses[0]["timer_overlap_ms"])
        self.assertFalse(summary[0]["passed"])
        self.assertIn("worker_cpu_coverage", summary[0]["failures"])
        self.assertIsNone(summary[0]["timer_covered"])
        self.assertEqual(late, [])

    def test_inconsistent_send_and_clock_fields(self):
        for key, value in (("readiness_waits", 3), ("group_late_ms", float("nan")),
                           ("recovery_hold_ms", 100), ("send_call_ms", 89), ("gap_ms", -1),
                           ("first_id_after_gap", 0), ("before_send_ms", True)):
            d = measured()
            gap = d["udp"]["timeline"]["sender_pauses"][0]
            gap[key] = value
            with self.assertRaises(ValueError, msg=key):
                rows(d)
        for key, value in (("covered", False), ("first_ms", 5.), ("last_ms", 178000.),
                           ("ticks", 6), ("period_ms", 5.), ("process_cpu_s", -1.),
                           ("overruns", [dict(due_ms=5., resumed_ms=13.)])):
            d = measured()
            d["udp"]["sender_probe"]["independent_timer"][key] = value
            with self.assertRaises(ValueError, msg=key):
                rows(d)

    def test_stale_outputs_removed_and_negative_decision_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            src = out / "input.json"
            d = measured()
            with patch.object(sys, "argv", ["report", folder, f"7:windows-2025:{src}"]):
                for empty in (False, True):
                    if empty:
                        d["udp"]["timeline"]["sender_pauses"] = []
                        d["udp"]["sender_probe"]["independent_timer"]["overruns"] = []
                    src.write_text(json.dumps(d))
                    with self.assertRaisesRegex(SystemExit, "Measurements exported"):
                        sender.main()
                    self.assertTrue((out / "windows-sender.csv").exists())
                    for suffix in ("pauses", "timer"):
                        self.assertEqual((out / f"windows-sender-{suffix}.csv").exists(), not empty)


if __name__ == "__main__":
    unittest.main()
