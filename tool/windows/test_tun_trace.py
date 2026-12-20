"""Replay a post-Xray failure without opening a network socket."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release_ipv6_udp as udp
import tun_trace as trace


def receipt():
    stages = trace.FORWARD + trace.ERRORS
    return dict(version=1, truncated=False,
                counts={name: 2949120 if name in trace.FORWARD else 0 for name in stages},
                sentinels={name: 7 if name in trace.FORWARD else 0 for name in stages},
                ranges={name: [] for name in stages})


class TraceTests(unittest.TestCase):
    def test_isolated_trace_pins(self):
        hashes = set(udp.TEST_WORKERS.values()) | set(trace.HASHES.values()) | {udp.PINNED["tun2socks.exe"]}
        self.assertEqual(len(hashes), 5)
        for variant in trace.HASHES:
            self.assertRegex(udp.worker_hashes(variant)["tun2socks.exe"], "^[0-9a-f]{64}$")
            for name in ("wintun.dll", "xray.exe"):
                self.assertEqual(udp.worker_hashes(variant)[name], udp.PINNED[name])

    def test_every_event_and_all_three_challenges_must_cross_each_boundary(self):
        self.assertTrue(trace.exact(dict(trace=receipt(), planned=2949120)))
        for stage in trace.FORWARD:
            with self.subTest(stage=stage):
                row = receipt()
                row["counts"][stage] -= 1
                self.assertFalse(trace.exact(dict(trace=row, planned=2949120)))
                row["sentinels"][stage] = 3
                with self.assertRaisesRegex(ValueError, "challenge"):
                    trace.validate(row)

    def test_observed_gap_shapes_are_not_proof_of_the_failing_stage(self):
        # 50682506382 supplied the missing ranges. The injected causes here
        # are alternative controls, not measurements of those worker internals.
        for start, end in [(2089728, 2090408), (2094536, 2095472)]:
            for stage in trace.ERRORS:
                row = receipt()
                row["counts"][stage] = end - start
                row["ranges"][stage] = [[start, end]]
                self.assertFalse(trace.exact(dict(trace=row, planned=2949120)))
                row["ranges"][stage][0][1] -= 1
                with self.assertRaisesRegex(ValueError, "IDs"):
                    trace.validate(row)

    def test_ignores_only_unfinished_tail(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "trace.jsonl"
            row = receipt()
            path.write_bytes(b"{}\n" + json.dumps(row).encode() + b'\n{"trun')
            self.assertEqual(trace.last_snapshot(path), row)
            row["truncated"] = True
            with self.assertRaisesRegex(ValueError, "incomplete"):
                trace.validate(row)
            path.write_bytes(b"")
            with patch.object(trace.time, "perf_counter", side_effect=[0, 3]):
                with self.assertRaisesRegex(AssertionError, "final"):
                    trace.last_snapshot(path)

    def test_precise_sender_tail_does_not_move_the_deadline(self):
        # A late timer returning inside the 300 us guard must still wait
        # until due. An already expired target must never sleep.
        with patch.object(udp.time, "perf_counter", side_effect=[1.0, 1.0008, 1.001, 2., 2.]), \
                patch.object(udp.time, "sleep") as pause:
            udp.wait_group(1.001, True)
            udp.wait_group(2., True)
            pause.assert_called_once()
            self.assertAlmostEqual(pause.call_args.args[0], .0007)


if __name__ == "__main__":
    unittest.main()
