"""Socket-free timing and coverage controls for the Windows phase A/B."""
from array import array
from contextlib import nullcontext
import errno
import math
import time
import unittest
from unittest.mock import Mock, call, patch

import runtime_udp_downlink as udp
import runtime_udp_phase as phase
import runtime_udp_sustained as load


def trace(arm, fixed_tail=0, seconds=udp.SECONDS):
    stamps = array("d")
    for base in range(0, seconds * udp.RATE, udp.BURST):
        actual = "A" if base >= (seconds - fixed_tail) * udp.RATE else arm
        first = 17 + phase.deadline(base, actual) + 0.0002
        stamps.extend(first + i * 0.00001 for i in range(udp.BURST))
    return stamps


class Phase(unittest.TestCase):
    def test_exact_schedule_and_size(self):
        self.assertEqual((udp.RATE, udp.BURST, udp.SECONDS, udp.GROUPS), (4096, 8, 60, 32))
        self.assertEqual(udp.COUNT * udp.SIZE, 300 * 1024 * 1024)
        offsets = []
        last = None
        for base in range(0, udp.COUNT + 1, udp.BURST):
            a, b = phase.deadline(base, "A"), phase.deadline(base, "B")
            self.assertEqual(a, base / 4096)
            offsets.append(b - a)
            if last is not None:
                self.assertIn(b - last, (255 / 131072, 257 / 131072))
            if base % udp.RATE == 0:
                self.assertEqual(a, b)
            last = b
        self.assertEqual((min(offsets), max(offsets), sum(offsets)), (-1 / 1024, 1 / 1024, 0))

    def test_observed_arm_uses_real_timestamps_not_labels(self):
        for arm, expected in (("A", 0), ("B", 1.708984375)):
            stamps = trace(arm)
            result = phase.summarize(17, stamps, arm)
            self.assertAlmostEqual(result["delta_ms"], expected)
            self.assertTrue(result["observed"])
            self.assertEqual(result["seconds_in_band"], 60)
            self.assertFalse(phase.summarize(17, stamps, "A" if arm == "B" else "B")["observed"])

    def test_incomplete_or_inconsistent_shift_is_visible(self):
        for fixed, accepted in ((12, True), (13, False)):
            result = phase.summarize(17, trace("B", fixed_tail=fixed), "B")
            self.assertEqual(result["seconds_in_band"], 60 - fixed)
            self.assertEqual(result["observed"], accepted)
        short = phase.summarize(17, trace("A")[:-1], "A")
        self.assertFalse(short["observed"])
        self.assertIsNone(short["delta_ms"])

    def test_within_run_reversal_is_measured_each_second(self):
        stamps = trace("ABBA", seconds=180)
        self.assertEqual(len(stamps) * udp.SIZE, 900 * 1024**2)
        result = phase.summarize(17, stamps, "ABBA")
        self.assertTrue(result["observed"])
        self.assertEqual("".join(w["arm"] for w in result["windows"]), "ABBA"*9)
        for i, row in enumerate(result["windows"]):
            self.assertEqual(phase.seconds_in_band(row), 5)
            self.assertEqual(row["groups"], 2560)
            self.assertAlmostEqual(row["concentration"], 1 if row["arm"] == "A" else 0)
            for j, value in enumerate(row["delta_ms"]):
                self.assertAlmostEqual(value, 0 if row["arm"] == "A" else 1.708984375)
                self.assertEqual(phase.deadline((i*5+j) * udp.RATE, "ABBA"), i*5+j)
        bad = result["windows"][1]["delta_ms"]
        bad[0] = 0
        self.assertTrue(phase.observed(result, len(stamps), "ABBA"))
        bad[1] = 0
        self.assertFalse(phase.observed(result, len(stamps), "ABBA"))
        partial = phase.summarize(17, stamps[:6*udp.RATE + 3], "ABBA")
        self.assertFalse(partial["observed"])
        self.assertTrue(phase.complete_record(partial, 6*udp.RATE + 3, "ABBA"))
        self.assertEqual(partial["windows"][1]["groups"], 513)
        self.assertIsNone(partial["windows"][2]["concentration"])
        fixed = phase.summarize(17, trace("A", seconds=180), "ABBA")
        self.assertFalse(fixed["observed"])

    def test_sweep_uses_b_across_all_windows_and_reports_partial_trace(self):
        for i in range(720):
            for offset in (0, 128, 384, 2559):
                group = (i * 2560 + offset) * udp.BURST
                self.assertEqual(phase.deadline(group, "SWEEP"), phase.deadline(group, "B"))
        result = phase.summarize(17, trace("SWEEP", seconds=12), "SWEEP")
        self.assertEqual(len(result["windows"]), 720)
        self.assertTrue(all(w["arm"] == "B" for w in result["windows"]))
        self.assertEqual([phase.seconds_in_band(w) for w in result["windows"][:4]], [5, 5, 2, 0])
        self.assertFalse(result["observed"])
        self.assertTrue(phase.complete_record(result, 12 * udp.RATE, "SWEEP"))
        self.assertFalse(phase.observed(result, 12 * udp.RATE, "ABBA"))

    def test_real_sender_keeps_every_id_and_recovery_bound_after_stall(self):
        class FakeEndpoint:
            def __init__(self):
                self.relay = self
                self.next_id = 0

            def header(self):
                return b""

            def verify_peer(self, peer):
                pass

            def sendto(self, data, peer):
                if int.from_bytes(data[:4], "big") != self.next_id or len(data) != udp.SIZE:
                    raise ValueError("Changed payload or out-of-sequence packet")
                self.next_id += 1
                return len(data)

        for arm in (None, "A", "B", "ABBA"):
            count = 180 * udp.RATE if arm == "ABBA" else udp.COUNT
            clock = [0.0]
            endpoint = FakeEndpoint()
            sender = udp.Sender(trace=True, phase_arm=arm)

            def sleep(seconds):
                if clock[0] < 15 <= clock[0] + seconds:
                    seconds += 0.2
                clock[0] += seconds

            with patch.object(udp.time, "sleep", sleep), patch.object(udp.time, "perf_counter", lambda: clock[0]), \
                    (load.duration(180) if arm == "ABBA" else nullcontext()):
                sender.run(0, endpoint, None, bytes(16))
            self.assertIsNone(sender.error)
            self.assertEqual(endpoint.next_id, count)
            self.assertEqual(len(sender.completed), count)
            self.assertTrue(any(b - a >= 0.2 for a, b in zip(sender.began, sender.began[1:])))
            self.assertTrue(all(b - a >= 0.03125 for a, b in zip(sender.began, sender.began[32:])))
            self.assertTrue(phase.summarize(0, sender.completed, arm or "A")["observed"])
            if arm is None:
                original = sender.completed
            elif arm == "A":
                self.assertEqual(original, sender.completed)

    def test_send_first_only_for_sustained_phase_probes(self):
        for arm in (None, "A", "B", phase.ABBA, phase.SWEEP):
            self.assertEqual(udp.Sender(phase_arm=arm).direct, arm in (phase.SWEEP, phase.ABBA))
        sender = udp.Sender(phase_arm=phase.SWEEP)
        relay = Mock()
        relay.sendto.side_effect = [3, OSError(errno.ENOBUFS, "queue full")]
        with patch.object(udp.select, "select") as ready:
            self.assertEqual(sender.send_direct(relay, b"abc", None, 1.0), 3)
            with self.assertRaises(OSError) as exc:
                sender.send_direct(relay, b"def", None, 1.0)
            self.assertEqual(exc.exception.errno, errno.ENOBUFS)
            ready.assert_not_called()
        self.assertEqual(relay.sendto.call_count, 2)
        self.assertEqual(sender.waits, 0)

    def test_false_ready_never_resets_the_original_deadline(self):
        sender = udp.Sender(phase_arm=phase.SWEEP)
        relay = Mock()
        relay.sendto.side_effect = [OSError(10035, "would block"),
                                    BlockingIOError(errno.EWOULDBLOCK, "retry"), 3]
        with patch.object(udp.time, "perf_counter", side_effect=[1.125, 1.25, 1.375, 1.5]), \
                patch.object(udp.select, "select", return_value=([], [relay], [])) as ready:
            with self.assertRaises(TimeoutError):
                sender.send_direct(relay, b"abc", None, 1)
        self.assertEqual(ready.call_args_list, [call([], [relay], [], .375), call([], [relay], [], .125)])
        self.assertEqual(sender.waits, 2)
        self.assertEqual(relay.sendto.call_count, 2)

    def test_would_block_retries_only_the_unsent_packet(self):
        for writable in (False, True):
            sender = udp.Sender(phase_arm=phase.SWEEP)
            relay = Mock()
            relay.sendto.side_effect = [OSError(10035, "would block"), 3]
            with patch.object(udp.time, "perf_counter", return_value=2.125), \
                    patch.object(udp.select, "select", return_value=([], [relay] if writable else [], [])):
                if writable:
                    self.assertEqual(sender.send_direct(relay, b"abc", None, 2), 3)
                else:
                    with self.assertRaises(TimeoutError):
                        sender.send_direct(relay, b"abc", None, 2)
            self.assertEqual(relay.sendto.call_args_list, [call(b"abc", None)] * (1 + writable))
            self.assertEqual(sender.waits, 1)

    def test_stalls_inside_a_group_are_distinct_from_late_wakes(self):
        clock = [0.]
        endpoint = Mock()
        endpoint.header.return_value = b""
        sender = udp.Sender(trace=True, phase_arm=phase.SWEEP)
        receiver = udp.Receiver(0, trace=True)

        def send(packet, peer):
            number = int.from_bytes(packet[:4], "big")
            if number == 1:
                clock[0] += .050
            receiver.accept(packet, bytes(16), clock[0], sender.began)
            return len(packet)

        def sleep(seconds):
            clock[0] += seconds + .080

        endpoint.relay.sendto.side_effect = send
        with patch.object(udp, "COUNT", 32 * udp.BURST), patch.object(udp.time, "sleep", sleep), \
                patch.object(udp.time, "perf_counter", lambda: clock[0]):
            sender.run(0, endpoint, None, bytes(16))
            rows = udp.timeline(0, sender, receiver)["sender_pauses"]
        self.assertIsNone(sender.error)
        self.assertEqual(sender.sent, receiver.received)
        self.assertEqual([x["first_id_after_gap"] for x in rows], [1, 26 * udp.BURST])
        for gap in rows:
            self.assertAlmostEqual(gap["gap_ms"], gap["before_send_ms"] + gap["send_call_ms"])
            self.assertEqual(gap["readiness_waits"], 0)
        self.assertAlmostEqual(rows[0]["send_call_ms"], 50)
        self.assertAlmostEqual(rows[1]["send_call_ms"], 0)
        self.assertAlmostEqual(rows[1]["group_late_ms"], 80)

    def test_witness_reports_only_overlapping_overruns_and_incomplete_coverage(self):
        trace = (.5, 2.5, 123, .02, [(.7, 1), (.9, 1.1), (1.8, 2.2), (2, 2.3)])
        report = udp.witness.summarize(trace, 1, 2)
        self.assertTrue(report["covered"])
        self.assertEqual(len(report["overruns"]), 2)
        self.assertAlmostEqual(report["overruns"][0]["due_ms"], -100)
        self.assertAlmostEqual(report["overruns"][1]["resumed_ms"], 1200)
        self.assertFalse(udp.witness.summarize(trace, .4, 2)["covered"])
        self.assertFalse(udp.witness.summarize(trace, 1, 2.6)["covered"])

    def test_witness_in_an_independent_interpreter(self):
        with udp.witness.observe() as finish:
            start = time.perf_counter()
            end = time.perf_counter()
            report = finish(start, end)
        self.assertTrue(report["covered"])
        self.assertGreater(report["ticks"], 0)
        self.assertLessEqual(report["first_ms"], 0)

    def test_bad_inputs(self):
        for base, arm in ((0, "C"), (-8, "B"), (7, "A")):
            with self.assertRaises(ValueError):
                phase.deadline(base, arm)
        stamps = trace("A")
        for value in (16.9, math.nan, math.inf):
            stamps[7] = value
            with self.assertRaises(ValueError):
                phase.summarize(17, stamps, "A")
        with self.assertRaises(ValueError):
            phase.summarize(17, None, "A")


if __name__ == "__main__":
    unittest.main()
