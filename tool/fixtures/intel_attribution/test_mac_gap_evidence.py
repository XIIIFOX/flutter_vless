"""Regression cases for the separate arm64 delivery gap and missing packet."""
import json
from pathlib import Path
import unittest

from mac_gap_evidence import balance, control, extract, locate, render


ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT/'build/dec16-udp/gh-sustained/49674091041/default-release-macos-26-1.zip'
RECEIPT = ROOT/'doc/release/evidence/sustained-2026-12-16/macos-gap.json'


def example():
    return dict(sent=32, received=31, lost=1, first_missing=29, last_missing=29,
                reordered=0, duplicates=0, bad_packets=0, unsent=0,
                missing_ranges=1, longest_missing=1, sample_count=4,
                max_gap_ms=1000, latency_p100_ms=625, control_packets=1)


class TestGap(unittest.TestCase):
    def test_only_one_candidate(self):
        starts = [0.,.125,.625,1.25]
        # Both intervals of .5 and .625 are feasible, so fail closed.
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            locate(example(),starts,starts)
        starts = [0.,.125,.625,.75]
        with self.assertRaisesRegex(ValueError,'separated'):
            locate(example(),starts,starts)
        starts = [0.,.5,.75,1.]
        with self.assertRaisesRegex(ValueError,'separated'):
            locate(example(),starts,starts)
        starts = [0.,.875,1.21875,1.5625]
        self.assertEqual(locate(example(),starts,starts), ((0.,.5),(1.,1.5),1))

    def test_unreliable_order_or_coverage(self):
        starts = [0.,.5,.75,1.0625]
        for field,bad in [('reordered',1),('duplicates',1),('sample_count',3),
                          ('bad_packets',1),('max_gap_ms',5000),('lost',2)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                locate(dict(example(),**{field:bad}),starts,starts)
        with self.assertRaises(ValueError):
            locate(dict(example(),first_missing=24,last_missing=24),starts,starts)

    def test_clip_timer_overlap_and_count_work(self):
        events = [{'kind':'late_tick','due':50.05,'to':50.15},
                  {'kind':'work','from':50.11,'to':50.12},
                  {'kind':'late_tick','due':50.18,'to':50.3}]
        r = control(events,50,.1,.2)
        self.assertAlmostEqual(r['overlap_ms'],70)
        self.assertEqual((r['late_ticks'], r['completed_work_checks']),(2,1))
        with self.assertRaises(ValueError):
            control(events,50,.4,.5)

    def test_exact_balance(self):
        p = dict(hev_packets=32, bridge_packets=32, hev_bytes=31*1312+68,
                 xray={'inbound>>>hev>>>traffic>>>downlink':32*1290,
                       'outbound>>>loopback>>>traffic>>>downlink':32*1280})
        r = dict(packets=32, blocked=0, dropped=0)
        g = dict(peer_writes=33, mb_packets=33, queue_heads=2, queue_queued=25, queue_popped=25,
                 queue_stale=0, queue_disposed=0, queue_peak=256, queue_overflow=1, queue_errors=1)
        self.assertEqual(balance(example(),p,r,g,1)['native_after_fallback'],6)
        for args in [(p,r,g,0), (dict(p,bridge_packets=31),r,g,1),
                     (p,dict(r,packets=33),g,1), (p,r,dict(g,peer_writes=32),1),
                     (p,r,dict(g,queue_popped=24),1)]:
            with self.assertRaises(ValueError):
                balance(example(),*args)

    def test_saved_offsets(self):
        result = json.loads(RECEIPT.read_text())
        gap, loss = result['gap'], result['loss']
        self.assertEqual(gap['verified_prefix'],gap['next_group']*8)
        self.assertEqual((gap['next_group'],loss['packet_id']), (20082,213549))
        self.assertLess(gap['end_bounds_s'][1],loss['group_send_s'][0])
        self.assertLess(result['overflow']['first_observed_s'],loss['group_send_s'][0])
        for item in (gap,loss):
            self.assertEqual(item['runtime']['gc_pauses_ge_1048576ns'],0)
        self.assertGreater(gap['control_inside_certain_gap']['completed_work_checks'],0)
        with self.assertRaisesRegex(ValueError,'artifact'):
            extract(RECEIPT)

    @unittest.skipUnless(ARCHIVE.is_file(), 'requires the original Actions ZIP')
    def test_pinned_artifact(self):
        self.assertEqual(render(extract(ARCHIVE)),RECEIPT.read_text())


if __name__ == '__main__':
    unittest.main()
