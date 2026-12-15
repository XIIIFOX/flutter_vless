"""Socket-free timing and coverage controls for the Windows phase A/B."""
from array import array
import math
import unittest
from unittest.mock import patch

import runtime_udp_downlink as udp
import runtime_udp_phase as phase


def trace(arm, fixed_tail=0):
    stamps = array("d")
    for base in range(0, udp.COUNT, udp.BURST):
        actual = "A" if base >= (udp.SECONDS - fixed_tail) * udp.RATE else arm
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

        for arm in (None, "A", "B"):
            clock = [0.0]
            endpoint = FakeEndpoint()
            sender = udp.Sender(trace=True, phase_arm=arm)

            def sleep(seconds):
                if clock[0] < 15 <= clock[0] + seconds:
                    seconds += 0.2
                clock[0] += seconds

            with patch.object(udp.time, "sleep", sleep), patch.object(udp.time, "perf_counter", lambda: clock[0]):
                sender.run(0, endpoint, None, bytes(16))
            self.assertIsNone(sender.error)
            self.assertEqual(endpoint.next_id, udp.COUNT)
            self.assertEqual(len(sender.completed), udp.COUNT)
            self.assertTrue(any(b - a >= 0.2 for a, b in zip(sender.began, sender.began[1:])))
            self.assertTrue(all(b - a >= 0.03125 for a, b in zip(sender.began, sender.began[32:])))
            self.assertTrue(phase.summarize(0, sender.completed, arm or "A")["observed"])
            if arm is None:
                original = sender.completed
            elif arm == "A":
                self.assertEqual(original, sender.completed)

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
