"""Offline checks for the dedicated published macOS replay. Never creates a tunnel."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_macos_release_hour as subject


class PublishedHourTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_refuse_local_launch_and_unverified_source(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, 'workflow_dispatch'):
            subject.verify_runner()
        path = self.root / next(iter(subject.FILES))
        path.parent.mkdir()
        path.write_text('broken')
        with self.assertRaisesRegex(ValueError, 'Unexpected fixture'):
            subject.adapt_fixture(self.root)

    def capture(self, seconds):
        self.summary = self.root / 'summary.md'
        self.log = self.root / 'native-tcp-utun.log'
        self.log.write_text(('MACOS_HEV_XRAY_VERSION=' + subject.VERSION + '\n') * 2)
        self.calibration = self.root / 'host-calibration.jsonl'
        row = dict(datagrams=4096, sha256_bytes=8388608, socket_thread_cpu_ns=200, sha256_thread_cpu_ns=80)
        self.calibration.write_text((json.dumps(row) + '\n') * (seconds // 30))
        phases = {'first_connection': seconds, 'reconnected': 10}
        report = dict(expected_phase_seconds=phases, phases=[], windows=[])
        for name, duration in phases.items():
            report['phases'].append(dict(phase=name, verified_bytes=duration * 5 * 2**20, mbit_s=41.94304,
                                         maximum_verified_progress_gap_s=0.075,
                                         cpu_excluding_client_and_origin_percent=37.5))
            for t in range(5, duration + 1, 5):
                report['windows'].append(dict(phase=name, elapsed_s=t, window_s=5, mbit_s=41.94304,
                                              verified_bytes=25 * 2**20, maximum_verified_progress_gap_s=0.075,
                                              rss_bytes=(28 + int(t == duration)) * 2**20, cpu_one_core_percent=42,
                                              remaining_cpu_one_core_percent=52 if t == 5 else 37, hev_cpu_one_core_percent=11))
        (self.root / 'native-tcp-utun.json').write_text(json.dumps(report))

    def check_replay(self, seconds):
        self.capture(seconds)
        with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(self.summary)}):
            subject.audit(self.root, seconds)
        self.assertIn('|reconnected|52428800|41.94304|75.00|37.50 / 52.00|1|28.00 / 29.00 / 29.00|',
                      self.summary.read_text())
        self.assertEqual(len((self.root / 'windows.csv').read_text().splitlines()), seconds // 5 + 3)

    def test_short(self):
        self.check_replay(180)

    def test_long(self):
        self.check_replay(3600)

    def test_delayed_source_does_not_waive_progress_check(self):
        self.capture(3600)
        path = self.root / 'native-tcp-utun.json'
        report = json.loads(path.read_text())
        phase = report['phases'][0]
        gap = 1.167432972
        phase.update(maximum_verified_progress_gap_s=gap, longest_progress_gaps=[dict(
            block_index=8022, verified_at_elapsed_s=101.438559, gap_s=gap,
            origin_scheduled_uptime_s=470.800992332, origin_generated_uptime_s=471.86254234,
            client_verified_uptime_s=471.964387512)])
        report['windows'][20]['maximum_verified_progress_gap_s'] = gap
        path.write_text(json.dumps(report))
        with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(self.summary)}):
            with self.assertRaisesRegex(ValueError, 'Progress gap.*first_connection'):
                subject.audit(self.root, 3600)
        self.assertIn('|first_connection|8022|101.439|1167.43|1061.55|101.85|', self.summary.read_text())
        self.assertIn('1.167432972', (self.root / 'windows.csv').read_text())

    def test_gap_without_source_timing_keeps_full_duration(self):
        phase = dict(phase='reconnected', longest_progress_gaps=[
            dict(block_index=8, verified_at_elapsed_s=1.5, gap_s=0.945)])
        self.assertEqual('|reconnected|8|1.500|945.00|—|—|', subject.gap_table([phase])[-1])

    def test_one_second_reconnect_window_fails_even_with_clean_summary(self):
        self.capture(180)
        path = self.root / 'native-tcp-utun.json'
        report = json.loads(path.read_text())
        report['windows'][-1]['maximum_verified_progress_gap_s'] = 1
        path.write_text(json.dumps(report))
        with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(self.summary)}):
            with self.assertRaisesRegex(ValueError, 'Progress gap.*reconnected'):
                subject.audit(self.root, 180)

    def test_missing_calibration(self):
        self.capture(180)
        self.calibration.write_text('')
        with self.assertRaisesRegex(ValueError, 'calibration'):
            subject.audit(self.root, 180)

    def test_stale_reconnect(self):
        self.capture(180)
        self.log.write_text('MACOS_HEV_XRAY_VERSION=' + subject.VERSION + '\nMACOS_HEV_XRAY_VERSION=26.11.9\n')
        with self.assertRaisesRegex(ValueError, 'Wrong embedded SDK version'):
            subject.audit(self.root, 180)


if __name__ == '__main__':
    unittest.main()
