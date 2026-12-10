import unittest

from check_macos_release_cpu_peaks import check


class ReleaseCpuPeaksTest(unittest.TestCase):
    def setUp(self):
        phases = {'first_connection': 3600, 'reconnected': 10}
        self.report = dict(verified_continuity=True, exact_transfer_verified=True,
                           expected_phase_seconds=phases,
                           windows=[dict(phase=phase, elapsed_s=second,
                                         remaining_cpu_one_core_percent=19.0,
                                         cpu_one_core_percent=52.0)
                                    for phase, length in phases.items()
                                    for second in range(5, length + 1, 5)])

    def test_uses_tunnel_cpu_in_both_phases(self):
        self.assertEqual(check(self.report), {'first_connection': 19.0, 'reconnected': 19.0})

    def test_single_peak_at_minute_42_is_visible_below_a_low_hourly_average(self):
        row = self.report['windows'][42 * 60 // 5 - 1]
        row.update(remaining_cpu_one_core_percent=300.0, cpu_one_core_percent=318.0)
        with self.assertRaisesRegex(ValueError, '300.00% at 2520.00 s'):
            check(self.report)

    def test_reconnect_and_missing_sample(self):
        self.report['windows'][-1]['remaining_cpu_one_core_percent'] = 50
        with self.assertRaisesRegex(ValueError, 'reconnected reached 50.00%'):
            check(self.report)
        self.report['windows'].pop()
        with self.assertRaisesRegex(ValueError, 'incomplete CPU coverage'):
            check(self.report)

    def test_nonfinite_values_and_failed_transfer(self):
        self.report['windows'][0]['remaining_cpu_one_core_percent'] = float('nan')
        with self.assertRaisesRegex(ValueError, 'invalid'):
            check(self.report)
        self.report['verified_continuity'] = False
        with self.assertRaisesRegex(ValueError, 'continuity'):
            check(self.report)


if __name__ == '__main__':
    unittest.main()
