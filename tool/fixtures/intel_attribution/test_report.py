"""Offline checks for same-guest attribution, including old large offsets."""
import unittest
from types import SimpleNamespace

from report import (Events, background, correlate, direct_hour, fixed_work,
                    gc_envelope, in_band, overlap, simultaneous_cost)


class AttributionTest(unittest.TestCase):
    def test_lateness_is_clipped_without_counting_expected_sleep(self):
        self.assertEqual(overlap([(1, 4), (3, 5), (5, 7)], 2, 6)[0], 4)
        self.assertEqual(overlap([(0, 1), (2, 4)], 1, 2), (0,0))
        self.assertEqual(overlap([(1, 6)], 2, 4), (2,2))

    def test_absence_of_wake_delay_is_not_significant(self):
        row = background([], 100, 101, 1, 200)
        self.assertEqual(row['background_at_least_pct'],100.)
        row = background([(99.5,101.5)], 100, 101, 1, 200)
        self.assertEqual(row['late_ms'],1000)
        self.assertEqual(row['background_median_ms'],0)
        self.assertEqual(row['background_at_least_pct'],0.)

    def test_periodic_hypothesis_is_fixed_to_uptime(self):
        self.assertTrue(in_band(1387))
        self.assertFalse(in_band(1397))
        self.assertFalse(in_band(1400))

    def test_indexed_control_matches_edge_overlap(self):
        records = [(1, 4), (4, 5), (7, 8)]
        for a, b in [(0, 1), (1, 4), (1, 9), (3, 5), (5, 7), (6, 8), (9, 10)]:
            self.assertEqual(overlap(Events(records),a,b), overlap(records,a,b))
        with self.assertRaisesRegex(ValueError, 'reordered'):
            Events([(1,4), (3,5)])

    def test_gate_is_inclusive_and_shifts_preserve_consecutive_peaks(self):
        rows = [dict(residual_pct=x, cost=y) for x,y in
                [(50,7),(52,9),(48,1),(47,1),(41,1),(40,1)]]
        check = simultaneous_cost(rows, 'cost')
        self.assertEqual(check['windows'], [1,2])
        self.assertEqual(check['zero_shift_mean_us'],8)
        self.assertEqual(check['shifts_at_least'],1)
        self.assertIsNone(simultaneous_cost(rows[2:], 'cost'))
        rows[-1]['cost'] = None
        self.assertIn('unresolved', simultaneous_cost(rows, 'cost'))

    def test_gc_is_a_coarse_envelope_without_interpolation(self):
        def point(t, cpu):
            return dict(elapsed_s=t, gc_cpu_seconds=cpu)
        phase = dict(go_runtime_start=point(0,0.2), go_runtime_windows=[point(60,.24)],
                     go_runtime_end=point(120,.27))
        self.assertEqual(gc_envelope(phase,55,60),40)
        self.assertEqual(gc_envelope(phase,59,64),70)
        self.assertEqual(gc_envelope(phase,60,65),30)

    def test_standalone_control_retains_every_window_and_missing_samples(self):
        control = SimpleNamespace(start=100, end=3700.5, late=[], direct=[],
            work=lambda a,b: [dict(socket_us=1, hash_us=3)] if a<3695 else [])
        summary, bins = direct_hour(control)
        self.assertEqual(summary['sampled'],719)
        self.assertEqual(bins[0]['mean_work_us'],4)
        self.assertIsNone(bins[719]['mean_work_us'])
        self.assertEqual(bins[-1]['end'],3700)
        control.end=3699.9
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            direct_hour(control)
        samples = [dict(socket_us=1, hash_us=x) for x in [1,1,10]]
        self.assertEqual(fixed_work(samples)['mean_work_us'],5)
        self.assertEqual(fixed_work(samples)['hash_us'],1)

    def test_historical_1003ms_gap_is_mostly_before_payload_generation(self):
        g=self.event()
        # Paired Intel job 150990867551, grouped block 43727.
        g.update(client_previous_progress_uptime_s=1395.613870552,
                 client_verified_uptime_s=1396.616902808, gap_s=1.003032256,
                 origin_pacing_started_uptime_s=1395.60763281, origin_scheduled_uptime_s=1395.618953261,
                 origin_payload_started_uptime_s=1396.611872813, origin_generated_uptime_s=1396.612169809,
                 origin_send_returned_uptime_s=1396.612297916)
        del g['hev_slowest_recv']
        c=SimpleNamespace(start=0,end=4000,late=[],direct=[])
        r=correlate(g,c)
        self.assertEqual(r['wait_requested_ms'],11.320451)
        self.assertEqual(r['wake_late_ms'],992.919552)
        self.assertEqual(r['post_send_ms'],4.604892)
        self.assertEqual(r['origin_start_ms'],998.002261)
        # Preserve the origin measurement even with missing downstream evidence.
        self.assertIn('unresolved',r)

    @staticmethod
    def event():
        i = 110603
        pos = i*65536
        return dict(block_index=i, stream_offset=pos, gap_s=1.25, client_previous_progress_uptime_s=200,
                    client_verified_uptime_s=201.25, client_slowest_recv_offset=pos+23736,
                    client_recv_count=3, utun_trace_status='complete',
                    origin_send_returned_uptime_s=199.98,
                    utun_slowest_recv=dict(start_offset=pos+23736,end_offset_exclusive=pos+26736,
                        batch_uptime_s=201.01,write_started_uptime_s=201.02,write_completed_uptime_s=201.03),
                    hev_slowest_recv=dict(start=pos,end=pos+65528,errors=0,ack_bytes=pos-8,
                        enter=200.9,read_start=200.91,read_end=200.92,output_end=201.1))

    def test_a_send_can_precede_the_previous_verification(self):
        c=SimpleNamespace(start=0,end=400,late=[(200.25,201.)],direct=[(199.5,200.5)])
        g=self.event()
        r=correlate(g,c)
        self.assertEqual(r['clock']['late_ms'],750)
        self.assertEqual(r['direct']['late_ms'],500)
        self.assertEqual(r['slow_byte_in_block'],23736)
        self.assertEqual(r['relative_ms']['origin_send_returned'],-20)
        g['hev_slowest_recv']['end'] -= 2**32
        with self.assertRaisesRegex(ValueError,'offsets disagree'):
            correlate(g,c)

    def test_missing_or_unrelated_control(self):
        g=self.event()
        del g['hev_slowest_recv']
        c=SimpleNamespace(start=0,end=400,late=[],direct=[])
        self.assertIn('unresolved',correlate(g,c))
        c.start=201
        with self.assertRaisesRegex(ValueError,'clock alignment'):
            correlate(g,c)


if __name__=='__main__':
    unittest.main()
