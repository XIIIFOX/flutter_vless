"""Offline guardrails for exact time and byte-domain joins."""
import unittest
from intel_history import block_match, bounds, cdf, spearman


class HistoryTest(unittest.TestCase):
    def test_tied_ranks(self):
        self.assertEqual(cdf([1, 3, 3, 7], 3), 75)
        self.assertEqual(spearman([1, 2, 2, 3], [6, 3, 3, 1]), -1)
        self.assertIsNone(spearman([1, 1], [4, 5]))

    def test_exact_anchor(self):
        row=dict(nonce_to_bulk_ready_ms=30, nonce_to_last_verified_block_ms=10030,
                 last_verified_block_timing=dict(client_verified_uptime_s=14.0),
                 origin_first_block_generated_uptime_s=4.007,phase_start_to_origin_first_block_generated_ms=57,
                 phase_start_to_connect_ms=20,seconds=10.001,
                 longest_progress_gaps=[dict(client_verified_uptime_s=7,verified_at_elapsed_s=3)])
        self.assertAlmostEqual(bounds(row)[1],4.0)
        row['origin_first_block_generated_uptime_s']+=.007
        with self.assertRaises(ValueError):
            bounds(row)

    def test_boundary_not_low_word(self):
        g=dict(block_index=110603,stream_offset=7248478208,
               client_previous_progress_uptime_s=5,client_verified_uptime_s=6)
        def candidate(offset,start=5.1,stop=5.8):
            return dict(tcp_payload_bytes_before=offset,before_write_completed_uptime_s=start,
                        after_write_completed_uptime_s=stop)
        valid=candidate(7248478208)
        others=[candidate(7248478208-2**32),candidate(7248478208+65536),
                candidate(7248478208-1),candidate(7248478208,4,4.8)]
        self.assertEqual(block_match(g,others+[valid]),valid)
        with self.assertRaises(ValueError):
            block_match(g,others)
        with self.assertRaises(ValueError):
            block_match(g,[valid,valid])
        g['stream_offset']%=2**32
        with self.assertRaises(ValueError):
            block_match(g,others)


if __name__=='__main__':
    unittest.main()
