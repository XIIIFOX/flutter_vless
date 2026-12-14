"""Offline checks for attribution, without changing production acceptance criteria."""
import unittest
from types import SimpleNamespace

from cpu_windows import association, compare, cost, receive_summary, summarize


def sample(dt=5, cpu=50, work=(1, 2, 3, 4, 5)):
    return cost(dict(duration_s=dt, mbit_s=209.7152/dt, residual_pct=cpu,
                     client_pct=4, origin_pct=1, hev_pct=10, process_pct=cpu+5,
                     process_system_pct=cpu*.7, up_pps=3700/dt, down_pps=7000/dt),
                [dict(socket_us=500, hash_us=1000*v-500) for v in work])


class WindowTest(unittest.TestCase):
    def test_window_673_keeps_failure_despite_lower_cost_per_byte(self):
        rows = [sample(dt=seconds, cpu=cpu_ms / (10*seconds))
                for seconds, cpu_ms in [(9.164915077, 1743.849), (3.479256702, 1192.480),
                                        (2.417962984, 1285.077)]]
        self.assertEqual([r['ge50'] for r in rows], [False, False, True])
        self.assertAlmostEqual(rows[-1]['cpu_pct'], 53.147092, places=5)
        self.assertLess(rows[-1]['cpu_ms'], 1313.6385)
        self.assertAlmostEqual(rows[-1]['above_50_ms'], 76.095508)

    def test_interior_wait_and_full_verification_are_distinct(self):
        clocks = SimpleNamespace(start=0, end=30, direct=[(9.8, 10.25)], late=[(10.1, 10.4)])
        phase = dict(interior_reads=dict(ge1s=0, ge250ms=1, ge100ms=1, max_s=.25, start=10,
                                         prefix=65528, block=5), verified_bytes=6*65536,
                     maximum_verified_progress_gap_s=1., progress_gaps_at_least_250ms=1,
                     progress_gaps_at_least_1s=1, origin_timer={},
                     longest_progress_gaps=[dict(gap_s=1.,client_previous_progress_uptime_s=9.5,
                                                 client_verified_uptime_s=10.5)])
        report = receive_summary(phase, clocks)
        self.assertAlmostEqual(report['interior']['longest_timer_late_ms'], 150)
        self.assertAlmostEqual(report['longest_gaps'][0]['longest_timer_late_ms'], 300)
        self.assertAlmostEqual(report['interior']['longest_direct_late_ms'], 250)
        self.assertAlmostEqual(report['longest_gaps'][0]['longest_direct_late_ms'], 450)
        phase['interior_reads']['prefix'] = 0
        with self.assertRaisesRegex(ValueError, 'first read'):
            receive_summary(phase, clocks)

    def test_no_gap_and_invalid_count(self):
        phase = dict(interior_reads=dict(ge1s=0, ge250ms=0, ge100ms=0, max_s=0),
                     verified_bytes=65536, maximum_verified_progress_gap_s=.1, origin_timer={},
                     progress_gaps_at_least_250ms=0, progress_gaps_at_least_1s=0, longest_progress_gaps=[])
        self.assertEqual(receive_summary(phase, None)['ge250ms'], 0)
        phase['progress_gaps_at_least_250ms'] = 1
        with self.assertRaisesRegex(ValueError, 'gap threshold'):
            receive_summary(phase, None)

    def test_faster_transfer_can_fail_with_the_same_cost(self):
        steady = sample(cpu=40)
        recovery = sample(dt=3.5, cpu=40*5/3.5)
        self.assertAlmostEqual(steady['cpu_ms'], recovery['cpu_ms'])
        self.assertEqual(steady['down_packets'], recovery['down_packets'])
        self.assertFalse(steady['ge50'])
        self.assertTrue(recovery['ge50'])
        self.assertAlmostEqual(recovery['above_50_ms'], 250)

    def test_threshold_and_sensitivity_are_independent(self):
        rows = [sample(cpu=40), sample(work=(1, 3, 500, 2, 800)), sample(cpu=42)]
        breach, = summarize(rows)['breaches']
        self.assertTrue(breach['ge50'])
        self.assertEqual(breach['above_50_ms'], 0)
        self.assertEqual(breach['control_ms'], 261.2)
        self.assertEqual(breach['drop_two_ms'], 2)
        self.assertEqual(breach['previous']['cpu_ms'], 2000)
        self.assertEqual(breach['relative_to_median']['drop_two_ms'], 1)

    def test_missing_control_and_wrong_volume_are_not_evidence(self):
        with self.assertRaisesRegex(ValueError, 'insufficient'):
            sample(work=(1, 2))
        with self.assertRaisesRegex(ValueError, 'volume'):
            cost(dict(duration_s=4, mbit_s=41.94), [])

    def test_compare_by_scheduled_slot_even_if_recovery_was_slow(self):
        rows = [dict(window=i, seconds=5, mbit_s=42, adapter_ms=1, **sample(cpu=32)) for i in range(1,37)]
        rows[5]['mbit_s'] = 31
        rows[8]['cpu_pct'] = 52
        rows[8]['seconds'] = 3
        rows[8]['cpu_ms'] = 1560
        c = compare(rows)
        self.assertEqual([r['recovery'] for r in c['pairs']], [6,9,18,21,30,33])
        self.assertEqual([r['steady'] for r in c['pairs']], [3,12,15,24,27,36])
        self.assertLess(c['pairs'][0]['recovery_over_steady']['mbit_s'], 1)
        self.assertEqual(c['pairs'][1]['recovery_over_steady']['cpu_pct'], 52/32)
        self.assertEqual(c['median_ratio']['cpu_pct'], 1)
        self.assertEqual(c['steady']['cpu_pct'], 32)
        self.assertEqual(c['recovery']['cpu_pct'], 9560/280)
        with self.assertRaisesRegex(ValueError, 'six pairs'):
            compare(rows[:-1])

    def test_shift_uses_only_overlapping_observations(self):
        rows = [dict(cpu_ms=x, control_ms=y) for x,y in [(1,3),(2,2),(3,1),(4,7)]]
        self.assertEqual(association(rows)['previous'], -1)


if __name__ == '__main__':
    unittest.main()
