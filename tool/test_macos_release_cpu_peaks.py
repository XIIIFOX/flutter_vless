import json
from pathlib import Path
import tempfile
import unittest

from check_macos_release_cpu_peaks import check, check_reports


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

    def test_intel_trial_two_rate_failure_still_reports_both_hot_windows(self):
        # 49004556741/attempts/1 completed all bytes at 41.324 Mbit/s.
        self.report['throughput_and_gap_verified'] = False
        self.report['expected_phase_seconds']['first_connection'] = 10
        self.report['windows'] = self.report['windows'][:2] + self.report['windows'][-2:]
        for row, end, cpu in zip(self.report['windows'], (4.9981, 10.1497), (51.109798, 50.324991)):
            row.update(elapsed_s=end, remaining_cpu_one_core_percent=cpu)
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / 'missing.json'
            second = Path(folder) / 'trial02.json'
            second.write_text(json.dumps(self.report))
            with self.assertRaises(ValueError) as failure:
                check_reports([missing, second])
            for evidence in ['missing.json', 'trial02.json', '51.11% at 5.00 s', '50.32% at 10.15 s']:
                self.assertIn(evidence, str(failure.exception))

    def test_nonfinite_values_and_failed_transfer(self):
        self.report['windows'][0]['remaining_cpu_one_core_percent'] = float('nan')
        with self.assertRaisesRegex(ValueError, 'invalid'):
            check(self.report)
        self.report['verified_continuity'] = False
        with self.assertRaisesRegex(ValueError, 'continuity'):
            check(self.report)


if __name__ == '__main__':
    unittest.main()
