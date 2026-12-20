"""Replay a post-Xray failure without opening a network socket."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release_ipv6_udp as udp
import tun_trace as trace
from test_report_udp_events import fixture
from trace_udp_path import recovery


def receipt():
    stages = trace.FORWARD + trace.ERRORS
    return dict(version=1, truncated=False,
                counts={name: 2949120 if name in trace.FORWARD else 0 for name in stages},
                sentinels={name: 7 if name in trace.FORWARD else 0 for name in stages},
                ranges={name: [] for name in stages})


class TraceTests(unittest.TestCase):
    def test_isolated_trace_pins(self):
        hashes = set(udp.TEST_WORKERS.values()) | set(trace.HASHES.values()) | {udp.PINNED["tun2socks.exe"]}
        self.assertEqual(len(hashes), 6)
        self.assertNotIn(udp.GUARDED_TUN, hashes)
        for variant in trace.HASHES:
            self.assertRegex(udp.worker_hashes(variant)["tun2socks.exe"], "^[0-9a-f]{64}$")
            for name in ("wintun.dll", "xray.exe"):
                self.assertEqual(udp.worker_hashes(variant)[name], udp.PINNED[name])

    def test_deadline_probe_requires_measured_timeout_matching_ids_and_retry(self):
        data = fixture()
        row = receipt()
        for stage in trace.FORWARD:
            row["counts"][stage] = data["planned"]
        first = 50 * udp.RATE + 800
        lost = [[first, first + 200]]
        for stage in ("ring_overflow", "io_error"):
            row["counts"][stage] = 200
            row["ranges"][stage] = lost
        row["counts"]["ring_sent"] -= 200
        row["waits"] = [dict(id=first, us=650001, outcome="overflow"),
                        dict(id=80 * udp.RATE + 801, us=301000, outcome="allocated")]
        replies = [dict(protocol=p, delay_ms=ms, sent_s=t, read_s=t + ms / 1000, done_s=t + ms / 1000 + .01,
                        verified=31 if p == "tcp" else 43)
                   for t, p, ms in udp.udp_side_flow.PROBE]
        verified = data["planned"] - 200
        data.update(trace=row, live_sha256=udp.worker_hashes("probe"), tun_build="probe",
                    delayed_reads=True, side_replies=replies, verified=verified,
                    verified_bytes=verified * udp.SIZE, mbps=verified * udp.SIZE * 8 / 180e6,
                    first_lost_ranges=lost, missing=200, first_missing=first,
                    sent_missing=200, delivery_success=False, success=False)
        data["received_100ms"][501] -= 200
        for s in data["samples"][51:]:
            s["verified"] -= 200
        self.assertTrue(recovery(data)["recovery_verified"])
        self.assertFalse(data["delivery_success"] or data["success"])
        for change in (dict(cleanup=False), dict(same_association=False), dict(max_gap_ms=1000)):
            self.assertFalse(recovery({**data, **change})["recovery_verified"])
        row["waits"][0]["us"] = 649999
        self.assertFalse(recovery(data)["recovery_verified"])
        row["waits"][0]["us"] = 650000
        row["ranges"]["io_error"] = [[first + 1, first + 201]]
        self.assertFalse(recovery(data)["recovery_verified"])
        row["ranges"]["io_error"] = lost
        row["waits"].pop()
        self.assertFalse(recovery(data)["recovery_verified"])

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

    def test_match_exact_ids_and_the_only_short_stage(self):
        row = receipt()
        start, end = 2089728, 2090408
        n = end - start
        row["counts"]["ring_overflow"] = n
        row["counts"]["ring_sent"] -= n
        row["ranges"]["ring_overflow"] = [[start, end]]
        report = dict(trace=row, sent=2949120, origin_packets=2949120, verified=2949120 - n,
                      duplicates=0, corrupt=0, reordered=0, first_lost_ranges=[[start, end]])
        self.assertTrue(trace.boundaries(report)["overflow_matches_missing"])
        for change in (dict(first_lost_ranges=[[start - 1, end - 1]]),
                       dict(first_lost_ranges=[[start, end - 1]]), dict(origin_packets=2949119),
                       dict(duplicates=1), dict(reordered=1), dict(corrupt=1)):
            self.assertFalse(trace.boundaries({**report, **change})["overflow_matches_missing"])
        row["counts"]["io_write"] -= 1
        self.assertFalse(trace.boundaries(report)["overflow_matches_missing"])
        self.assertEqual(trace.boundaries(report)["gvisor_ok_to_io_write"], 1)

    def test_slow_tcp_peer_must_account_for_every_missing_udp_id(self):
        # 50687169320, normal 8 MiB Wintun ring, both Server versions.
        planned = 180 * 4096
        for missing, ranges in (
            (1582, [[260337, 260952], [366881, 367848]]),
            (2763, [[260357, 261088], [366840, 367832], [473344, 474384]]),
        ):
            with self.subTest(missing=missing):
                row = receipt()
                for stage in trace.FORWARD:
                    row["counts"][stage] = planned
                row["counts"]["ring_sent"] -= missing
                row["counts"]["ring_overflow"] = missing
                row["ranges"]["ring_overflow"] = ranges
                report = dict(trace=row, planned=planned, sent=planned, origin_packets=planned,
                              verified=planned - missing, duplicates=0, corrupt=0, reordered=0,
                              first_lost_ranges=ranges)
                self.assertFalse(trace.exact(report))
                self.assertTrue(trace.boundaries(report)["overflow_matches_missing"])
                a, b = ranges[-1]
                report["first_lost_ranges"] = ranges[:-1] + [[a + 1, b + 1]]
                self.assertFalse(trace.boundaries(report)["overflow_matches_missing"])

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
