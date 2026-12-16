"""Regression tests for the channel loss evidence and timing bounds."""
import unittest

from channel_losses import bracket, burst_control, location


class BetweenStages(unittest.TestCase):
    def setUp(self):
        self.total = dict(sent=128, received=120, lost=8, first_missing=80, last_missing=87,
                          missing_ranges=1, longest_missing=8, drain_ms=2010, unsent=0,
                          bad_packets=0, duplicates=0, reordered=0, control_packets=1)
        self.path = dict(bridge_packets=121, full_xray_volume=True, matched_egress=True,
                         udp_full_buffer_delta=8)
        self.reads = dict(packets=121, blocked=0, dropped=0)
        self.g = dict(mb_packets=129, peer_writes=129, queue_heads=6, queue_queued=61,
                      queue_popped=61, queue_stale=0, queue_disposed=0, queue_peak=55,
                      queue_overflow=1)

    def test_isolate_queue_and_spill(self):
        row = location(self.total, self.path, self.reads, self.g)
        self.assertTrue(row["between_peer_and_hev"])
        self.assertEqual((row["outside"], row["peer_writes"], row["bridge"]), (62, 128, 120))
        # Kernel counts are for the host. A different delta cannot change
        # the location inferred from synchronized application counts.
        self.path["udp_full_buffer_delta"] = 99
        row = location(self.total, self.path, self.reads, dict(self.g, spill_sent=8, spill_seen=8))
        self.assertTrue(row["between_peer_and_hev"])
        self.assertEqual(row["outside"], 54)

    def test_unreconciled(self):
        for source, key in [(self.total,"reordered"), (self.path,"bridge_packets"),
                            (self.g,"peer_writes"), (self.g,"mb_packets"),
                            (self.reads,"dropped"), (self.reads,"packets"),
                            (self.g,"queue_popped"), (self.g,"queue_stale")]:
            with self.subTest(key=key):
                source[key] += 1
                row = location(self.total, self.path, self.reads, self.g)
                self.assertFalse(row["between_peer_and_hev"])
                source[key] -= 1
        del self.g["mb_packets"]
        row = location(self.total, self.path, self.reads, self.g)
        self.assertFalse(row["between_peer_and_hev"])
        self.assertIsNone(row["dispatched"])

    def test_prior_loss_requires_matching_native_and_protocol_counts(self):
        g = dict(self.g, mb_packets=121, peer_writes=121)
        self.path.update(full_xray_volume=False, xray={
            "outbound>>>loopback>>>traffic>>>downlink": 120 * 1280,
            "inbound>>>hev>>>traffic>>>downlink": 120 * 1302})
        self.assertTrue(location(self.total, self.path, self.reads, g, "ipv6")["before_xray_volume"])
        self.assertFalse(location(self.total, self.path, self.reads, g, "ipv4")["before_xray_volume"])
        self.path["xray"]["outbound>>>loopback>>>traffic>>>downlink"] += 1
        self.assertFalse(location(self.total, self.path, self.reads, g, "ipv6")["before_xray_volume"])

    def test_discontinuous_ranges(self):
        self.total["last_missing"] = 89
        with self.assertRaises(ValueError):
            location(self.total, self.path, self.reads, self.g)
        self.total.update(missing_ranges=2, longest_missing=4)
        self.assertTrue(location(self.total, self.path, self.reads, self.g)["between_peer_and_hev"])

    def test_overdue_timer_overlap_clipped_to_actual_send(self):
        bursts = [[0]*4+[101,101.5], [0]*4+[102,103]]
        frames = [dict(time=100+i, go=dict(gc_cpu_seconds=.004*i)) for i in [0, 1, 4]]
        total = dict(max_burst_ms=1000, max_gap_ms=821)
        ticks = [{"kind": "late_tick", "due": a, "to": b} for a,b in ((101.5,102.25),(102.5,103.1))]
        result = burst_control(total, frames, bursts, ticks)
        self.assertEqual(result["longest_burst_index"], 1)
        self.assertEqual(result["late_tick_overlap_ms"], 750)
        self.assertEqual(result["max_verification_gap_ms"], 821)
        self.assertAlmostEqual(result["gc_cpu_ms"], 12)
        with self.assertRaises(ValueError):
            burst_control(total, frames, bursts, ticks * 2)

    def test_order_does_not_follow_from_cumulative_overflow_alone(self):
        def sample(t, writes, failures):
            return dict(time=100+t, go=dict(peer_writes=writes, queue_errors=failures))
        bursts = [[0]*4+[100+i,100+i+.25,0,0,8] for i in range(16)]
        def timing(t, writes, failures):
            frames = [sample(0,1,0), sample(5,32,0), sample(t,writes,failures)]
            return bracket(self.total, frames, bursts)["fallback_before_loss"]
        self.assertTrue(timing(9,81,1))
        self.assertFalse(timing(10,81,1))
        self.assertFalse(timing(9,82,1))
        self.assertFalse(timing(9,81,0))


if __name__ == "__main__":
    unittest.main()
