"""Offline counter tests for the failed single-flow macOS spill path."""
import unittest

from spill_stall import balance, gap_candidates, stall


def stage(start, resume, sent, seen, pending, expired=0):
    return dict(spill_started=start, spill_resumed=resume, spill_sent=sent, spill_seen=seen,
                spill_pending=pending, guard_expired=expired, read8_packets=sent,
                queue_heads=0, queue_queued=0, start_s=0, end_s=1)


class SpillStallTests(unittest.TestCase):
    def setUp(self):
        # 12 offered -> 10 read -> 8 HEV -> 7 delivered. The initial proof
        # adds one packet at both reads. Four native sends remain unqueued.
        self.total = dict(sent=12, received=7, lost=5, bad_packets=0, duplicates=0, reordered=0)
        self.path = dict(xray={"outbound>>>loopback>>>traffic>>>downlink": 10*1280,
                               "inbound>>>hev>>>traffic>>>downlink": 10*1290},
                         matched_egress=True, udp_full_buffer_delta=4)
        self.reads = dict(packets=9, blocked=2, dropped=1)
        self.g = dict(read8_packets=11, mb_packets=11, peer_writes=11, queue_heads=2,
                      queue_queued=5, queue_popped=5, queue_errors=0, queue_overflow=1,
                      spill_started=1, spill_sent=4, spill_seen=2, spill_pending=2, spill_resumed=0,
                      guard_waits=1, guard_resumed=0, guard_cancelled=0, guard_expired=1)

    def test_loss_boundaries_and_host_noise(self):
        out = balance(self.total, self.path, self.reads, self.g)
        self.assertEqual((out["before_xray"], out["spill_pending"], out["hev_dropped"]), (2, 2, 1))
        self.assertTrue(out["host_equals_pre_hev_loss"])
        self.path["udp_full_buffer_delta"] += 1
        self.assertFalse(balance(self.total, self.path, self.reads, self.g)["host_equals_pre_hev_loss"])

    def test_incomplete_receipts(self):
        for field in ("queue_popped", "read8_packets", "spill_seen", "spill_resumed", "guard_expired"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                balance(self.total, self.path, self.reads, dict(self.g, **{field: 1-self.g[field]}))
        for key in self.path["xray"]:
            self.path["xray"][key] += 1
            with self.assertRaises(ValueError):
                balance(self.total, self.path, self.reads, self.g)
            self.path["xray"][key] -= 1

    def test_expiry_with_lost_native_packet_keeps_fast_path_closed(self):
        # First episode fully recovered. The second loses a packet. All
        # subsequent writes go native even when the reader keeps up.
        rows = [stage(1, 1, 4, 4, 0), stage(1, 0, 3, 2, 1, 1),
                stage(0, 0, 400, 400, 1), stage(0, 0, 0, 0, 1)]
        result = stall(rows)
        self.assertEqual(result["final_pending"], 1)
        self.assertEqual(result["remaining_spill_sent"], 400)
        for key in ("queue_heads", "queue_queued", "spill_resumed", "spill_seen", "spill_pending"):
            altered = dict(rows[2])
            altered[key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                stall([*rows[:2], altered, rows[-1]])

    def test_late_delivery_can_restore_fast_path(self):
        rows = [stage(1, 0, 3, 2, 1, 1), stage(0, 1, 0, 1, 0)]
        self.assertIsNone(stall(rows))
        self.assertIsNone(stall([stage(0, 0, 0, 0, 0)]))

    def test_gap_counts_only_whole_empty_interior_bins(self):
        # Ignore startup, shutdown, an eight-bin pause and sends on both edges.
        rx = [0]*10 + [1] + [0]*8 + [1] + [0]*9 + [4] + [0]*12
        tx = [0]*10 + [1] + [0]*8 + [1, 2] + [0]*7 + [1, 1] + [0]*12
        data = dict(sent_by_100ms=tx, received_by_100ms=rx, sent=6, received=6)
        self.assertEqual(gap_candidates(data), [dict(start_s=2.0, end_s=2.9,
                                                     send_completions=3, sending_bins=2,
                                                     verified_next_bin=4)])
        self.assertEqual(gap_candidates(dict(data, sent_by_100ms=rx))[0]["send_completions"], 0)

    def test_gap_rejects_mismatched_clocks_or_totals(self):
        data = dict(sent_by_100ms=[1, 2], received_by_100ms=[1, 2], sent=3, received=3)
        for key, value in (("sent", 2), ("received", 4), ("sent_by_100ms", [3]),
                           ("received_by_100ms", [-1, 4]), ("sent_by_100ms", [True, 2])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                gap_candidates(dict(data, **{key: value}))


if __name__ == "__main__":
    unittest.main()
