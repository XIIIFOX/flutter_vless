"""Receipt integrity checks for the Wintun pressure experiment."""
from unittest.mock import patch
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import runtime_udp_ring as ring
import runtime_udp_checkpoint as checkpoint
import report_udp_sustained as report
from test_report_udp_sustained import controlled


def fixture(mode="queue"):
    q = dict.fromkeys(ring.FIELDS, 0)
    if mode == "queue":
        q.update(overflows=600, queued=6000, drained=6000, peak_packets=1593, peak_bytes=2115504,
                 max_age_us=378514)
    return dict(mode=mode, injected=0 if mode == "native" else 600, actual=0,
                pulses=0 if mode == "native" else 3, queue=q, recovery_us=[0 if mode == "native" else 377000]*3)


class PressureTest(unittest.TestCase):
    def test_queue_recovery_on_host(self):
        # Run the same queue as the diagnostic worker with a fake allocator.
        # Only the Windows pressure workflow requires Go on the host.
        if not shutil.which("go") and os.getenv("UDP_RING", "off") in ("", "off"):
            self.skipTest("Go is required for the portable Wintun queue tests")
        env = dict(os.environ, GOWORK="off", GOFLAGS="")
        for key in ("GOOS", "GOARCH"):
            env.pop(key, None)
        with tempfile.TemporaryDirectory() as work:
            files = ("udp_ring_queue.go", "udp_ring_queue_test.go")
            for name in files:
                shutil.copyfile(Path(__file__).with_name(name + ".in"), Path(work) / name)
            subprocess.run(["go", "test", "-count=1", "-run",
                            "^TestRing(RecoveryAcrossLosses|PersistentRefusal)$", *files],
                           cwd=work, env=env, check=True, timeout=180)

    def test_refusals_do_not_become_a_sender_phase_estimate(self):
        d = controlled()
        windows = report.tables(d, "1234", "windows-2025")[1]
        d["ring_mode"] = "drop"
        rows, pairs = report.abba_rows(d, windows)
        self.assertEqual(len(rows), 36)
        self.assertEqual(sum(r["trigger_ids_sent"] for r in rows), 3)
        self.assertEqual(sum(r["trigger_ids_sent"] for r in pairs), 3)
        self.assertTrue(all(r["refusal_experiment"] and r["b_minus_a_process_mean"] is None
                            and r["a_process_mean"] is not None for r in pairs))

    def test_admission(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(ring.requested())
            os.environ["FV_WINTUN_RING"] = "drop"
            with self.assertRaises(ValueError):
                ring.requested()
            os.environ.update(UDP_DURATION="checkpointabba-ipv6", FV_WINTUN_ISOLATE_SENDER="1")
            self.assertEqual(ring.requested(), "drop")
            os.environ["UDP_DURATION"] = "checkpoint60sweep-ipv6"
            with self.assertRaises(ValueError):
                ring.requested()
            os.environ["FV_WINTUN_RING"] = "native"
            self.assertEqual(ring.requested(), "native")

    def test_replay(self):
        d = controlled()
        d.update(ring_mode="queue", sender_process="spawn")
        d["checkpoint_inputs"] += [f"{i:064x}" for i in (10, 11)]
        d["checkpoint"]["ring"] = fixture()
        row, = report.ring_rows(d, "1234", "windows-2025")
        self.assertEqual(row["drained"], 6000)
        self.assertTrue(row["verified"])
        d["checkpoint"]["ring"]["pulses"] = 2
        with self.assertRaises((ValueError, AssertionError)):
            report.ring_rows(d, "1234", "windows-2025")

    def test_original_does_not_accept_queue_fields(self):
        d = controlled()
        raw = {k:v for k,v in d["checkpoint"].items() if k not in ("valid", "verified")}
        raw["ring"] = fixture()
        with self.assertRaises(ValueError):
            checkpoint.validate(raw, 5, d)

    def test_completed_queue_does_not_certify_downstream_delivery(self):
        d = controlled()
        d["ring_mode"] = "queue"
        raw = {k: v for k, v in d["checkpoint"].items() if k not in ("valid", "verified")}
        raw["ring"] = fixture()
        self.assertTrue(checkpoint.validate(raw, 5, d)["verified"])
        d["udp"]["verified"] -= 1
        receipt = checkpoint.validate(raw, 5, d)
        self.assertTrue(receipt["valid"])
        self.assertFalse(receipt["verified"])

    def test_matched_but_incomplete(self):
        self.assertTrue(ring.validate(fixture(), "queue"))
        self.assertFalse(ring.validate(fixture("drop"), "drop"))
        self.assertTrue(ring.complete_pressure(fixture("drop")))
        for changes in (dict(pending=1, drained=5999), dict(expired=2, dropped=2, drained=5998),
                        dict(max_age_us=1111111), dict(peak_bytes=1327), dict(max_age_us=0)):
            r = fixture()
            r["queue"].update(changes)
            self.assertFalse(ring.validate(r, "queue"))
        r = fixture()
        r["recovery_us"][1] = 375999
        self.assertFalse(ring.validate(r, "queue"))

    def test_no_injection_in_native(self):
        r = fixture("native")
        self.assertTrue(ring.validate(r, "native"))
        r["pulses"] = 1
        with self.assertRaises(ValueError):
            ring.validate(r, "native")

    def test_invalid_counters_and_provenance(self):
        for changes in (dict(pending=-1), dict(queued=0), dict(peak_packets=4097), dict(overflows=599),
                        dict(peak_bytes=4194305), dict(expired=1), dict(direct_errors=1), dict(errors=False)):
            r = fixture()
            r["queue"].update(changes)
            with self.assertRaises(ValueError):
                ring.validate(r, "queue")
        with self.assertRaises(ValueError):
            ring.validate(fixture(), "drop")


if __name__ == "__main__":
    unittest.main()
