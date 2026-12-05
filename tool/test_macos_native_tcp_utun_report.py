"""Regression cases for hosted macOS native TCP receipts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name('summarize_macos_native_tcp_utun.py')
DESKTOP_POLICY = 'gogc=100 gomemlimit_bytes=201326592'
LEGACY_POLICY = 'gogc=10 gomemlimit_bytes=31457280'


def receipt(name, **fields):
    return name + '=' + json.dumps(fields)


class NativeTCPReportTest(unittest.TestCase):
    def run_report(self, rows, status=0, policy_flag=(), runner_arch='x86_64', vision_peer=None,
                   shipped_runtime=False, long_shipped_normal=False, long_prepared_normal=False):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / 'native-tcp-utun.log').write_text('\n'.join(rows))
            (output / 'runner.txt').write_text(runner_arch + '\n')
            vision_args = []
            if vision_peer is not None:
                (output / 'vision-peer.json').write_text(json.dumps(vision_peer))
                vision_args = ['--vision', vision_peer['profile']]
            duration = '2700'
            if shipped_runtime:
                vision_args.append('--shipped-runtime')
                duration = '90' if vision_peer['profile'] == 'pressure' else '600'
            if long_shipped_normal:
                vision_args.append('--long-shipped-normal')
                duration = '3600'
            if long_prepared_normal:
                vision_args.append('--long-prepared-normal')
                duration = '3600'
            call = subprocess.run([sys.executable, str(SCRIPT), directory, str(status), duration, '10',
                                   *policy_flag, *vision_args],
                                  capture_output=True, text=True)
            return call.returncode, json.loads((output / 'native-tcp-utun.json').read_text())

    def full_log(self, final_minute_cpu, policy=DESKTOP_POLICY, first_seconds=2700):
        rows = []
        for phase, seconds in [('first_connection', first_seconds), ('reconnected', 10)]:
            for t in range(5, seconds + 1, 5):
                cpu = final_minute_cpu if t > 2640 else 35
                rows.append(receipt('MACOS_HEV_PERF', phase=phase, elapsed_s=t, window_s=5,
                                    maximum_verified_progress_gap_s=0.1, rss_bytes=30000000,
                                    remaining_cpu_one_core_percent=cpu, cpu_one_core_percent=cpu + 5,
                                    verified_bytes=5 * 5 * 1024**2))
            rows.append(receipt('MACOS_NATIVE_TCP_RESULT', phase=phase, verified_bytes=seconds * 5 * 1024**2,
                                core_memory_policy=policy,
                                mbit_s=41.94, maximum_verified_progress_gap_s=0.1))
            rows.append(receipt('MACOS_NATIVE_TCP_HEV_EXIT', phase=phase, stop_requested=True, result=0))
        rows.append(receipt('MACOS_NATIVE_TCP_ROUTE_CLEANUP', closed_owned_fd=True, close_errno=0,
                            test_route_restored=True, default_ipv4_restored=True))
        rows.append('PASS native Darwin TCP, exact forwarding and reconnect, owned host route restored')
        return rows

    def test_exact_load_and_last_minute_below_threshold(self):
        for arch in ['x86_64', 'arm64']:
            with self.subTest(arch=arch):
                code, report = self.run_report(self.full_log(49.9), runner_arch=arch)
                self.assertEqual(code, 0)
                self.assertEqual(report['runner_arch'], arch)
                self.assertTrue(report['core_memory_policy_verified'])
                self.assertTrue(report['cpu']['residual_mean_and_last_60s_below_target'])

    def test_one_phase_on_legacy_policy_fails_desktop_qualification(self):
        rows = [row.replace(DESKTOP_POLICY, LEGACY_POLICY) if 'MACOS_NATIVE_TCP_RESULT=' in row and
                '"reconnected"' in row else row for row in self.full_log(49.9)]
        code, report = self.run_report(rows)
        self.assertNotEqual(code, 0)
        self.assertTrue(report['exact_transfer_verified'])
        self.assertEqual(report['expected_core_memory_policy'], DESKTOP_POLICY)
        self.assertFalse(report['core_memory_policy_verified'])

    def test_legacy_reanalysis_requires_explicit_flag(self):
        rows = self.full_log(49.9, policy=LEGACY_POLICY)
        self.assertNotEqual(self.run_report(rows)[0], 0)
        code, report = self.run_report(rows, policy_flag=('--legacy-30',))
        self.assertEqual(code, 0)
        self.assertEqual(report['expected_core_memory_policy'], LEGACY_POLICY)
        self.assertTrue(report['core_memory_policy_verified'])

    def test_single_verified_gap_fails_with_exact_bytes_and_low_cpu(self):
        rows = self.full_log(24)
        for index, row in enumerate(rows):
            if row.startswith('MACOS_HEV_PERF=') and '"elapsed_s": 310,' in row:
                rows[index] = row.replace('"maximum_verified_progress_gap_s": 0.1',
                                          '"maximum_verified_progress_gap_s": 1.36')
                break
        code, report = self.run_report(rows)
        self.assertNotEqual(code, 0)
        self.assertTrue(report['exact_transfer_verified'])
        self.assertTrue(report['core_memory_policy_verified'])
        self.assertTrue(report['cpu']['residual_mean_and_last_60s_below_target'])
        self.assertFalse(report['verified_continuity'])

    def test_vision_pressure_requires_two_owned_acceptances_and_adaptation(self):
        transport = 'vless-raw-reality-vision'
        peer = {'transport': transport, 'inner_tls': False, 'profile': 'pressure',
                'owned_peer_verified_acceptances': 2, 'peer_alive_at_probe_exit': True}

        def pressure_log(limit):
            rows = []
            for line in self.full_log(24):
                if line.startswith('MACOS_NATIVE_TCP_RESULT='):
                    name, encoded = line.split('=', 1)
                    row = json.loads(encoded)
                    row.update(transport=transport, inner_tls=False,
                               core_memory_policy=f'gogc=100 gomemlimit_bytes={limit}',
                               go_runtime_windows=[{'memory_limit_bytes': limit, 'heap_live_bytes': 205 * 1024**2}])
                    line = receipt(name, **row)
                rows.append(line)
            return rows

        adapted = pressure_log(224 * 1024**2)
        code, report = self.run_report(adapted, vision_peer=peer)
        self.assertEqual(code, 0)
        self.assertTrue(report['vision']['verified'])
        self.assertNotEqual(self.run_report(adapted, vision_peer=dict(peer, owned_peer_verified_acceptances=1))[0], 0)
        code, report = self.run_report(pressure_log(192 * 1024**2), vision_peer=peer)
        self.assertNotEqual(code, 0)
        self.assertTrue(report['exact_transfer_verified'])
        self.assertFalse(report['vision']['pressure_verified'])

    def test_published_vision_preserves_unknown_policy_and_rejects_misattribution(self):
        transport = 'vless-raw-reality-vision'
        for profile, seconds, domains in [('normal', 600, 0), ('pressure', 90, 770000), ('normal', 3600, 0)]:
            with self.subTest(profile=profile, seconds=seconds):
                peer = {'transport': transport, 'inner_tls': False, 'profile': profile,
                        'owned_peer_verified_acceptances': 2, 'peer_alive_at_probe_exit': True,
                        'synthetic_heap_domains': domains}
                rows = []
                for line in self.full_log(24, policy=None, first_seconds=seconds):
                    if line.startswith('MACOS_NATIVE_TCP_RESULT='):
                        name, encoded = line.split('=', 1)
                        row = json.loads(encoded)
                        row.update(transport=transport, inner_tls=False, runtime_variant='published', tunnel_mtu=1500,
                                   go_runtime_start=None, go_runtime_end=None, go_runtime_windows=[])
                        line = receipt(name, **row)
                    rows.append(line)
                code, report = self.run_report(rows, vision_peer=peer, shipped_runtime=True,
                                               long_shipped_normal=seconds == 3600)
                self.assertEqual(code, 0)
                self.assertIsNone(report['core_memory_policy_verified'])
                self.assertTrue(report['runtime_variant_verified'])
                self.assertIsNone(report['vision']['pressure_verified'])
                forged = [line.replace('"core_memory_policy": null', '"core_memory_policy": "fake-go-policy"')
                          for line in rows]
                code, report = self.run_report(forged, vision_peer=peer, shipped_runtime=True,
                                               long_shipped_normal=seconds == 3600)
                self.assertNotEqual(code, 0)
                self.assertFalse(report['runtime_variant_verified'])

    def test_final_minute_at_threshold_fails_after_writing_report(self):
        code, report = self.run_report(self.full_log(50))
        self.assertNotEqual(code, 0)
        self.assertTrue(report['exact_transfer_verified'])
        self.assertTrue(report['verified_continuity'])
        self.assertFalse(report['cpu']['residual_mean_and_last_60s_below_target'])

    def test_prepared_vision_hour_uses_rebuilt_runtime_and_checks_final_cpu(self):
        transport = 'vless-raw-reality-vision'
        peer = {'transport': transport, 'inner_tls': False, 'profile': 'normal',
                'owned_peer_verified_acceptances': 2, 'peer_alive_at_probe_exit': True,
                'synthetic_heap_domains': 0}

        def prepared_log(last_cpu, mtu=4000):
            updated = []
            for line in self.full_log(last_cpu, first_seconds=3600):
                if line.startswith('MACOS_NATIVE_TCP_RESULT='):
                    name, encoded = line.split('=', 1)
                    row = json.loads(encoded)
                    count = 60 if row['phase'] == 'first_connection' else 0
                    row.update(transport=transport, inner_tls=False, runtime_variant='prepared', tunnel_mtu=mtu,
                               go_runtime_start={}, go_runtime_end={}, go_runtime_windows=[{}] * count)
                    line = receipt(name, **row)
                updated.append(line)
            return updated

        code, report = self.run_report(prepared_log(49.9), vision_peer=peer, long_prepared_normal=True)
        self.assertEqual(code, 0)
        self.assertEqual(report['expected_phase_seconds'], {'first_connection': 3600, 'reconnected': 10})
        self.assertTrue(report['runtime_variant_verified'])
        code, report = self.run_report(prepared_log(50), vision_peer=peer, long_prepared_normal=True)
        self.assertNotEqual(code, 0)
        self.assertFalse(report['cpu']['residual_mean_and_last_60s_below_target'])
        code, report = self.run_report(prepared_log(49.9, mtu=1500), vision_peer=peer, long_prepared_normal=True)
        self.assertNotEqual(code, 0)
        self.assertFalse(report['runtime_variant_verified'])

    def test_partial_or_malformed_window_preserves_failure_diagnostics(self):
        rows = [receipt('MACOS_HEV_PERF', phase='first_connection', elapsed_s=5),
                receipt('MACOS_NATIVE_TCP_FAILED_PHASE', verified_prefix_bytes=2555904)]
        code, report = self.run_report(rows, status=1)
        self.assertNotEqual(code, 0)
        self.assertIsNone(report['cpu']['residual_mean_and_last_60s_below_target'])
        self.assertFalse(report['exact_owned_host_route_restored'])
        self.assertEqual(report['diagnostics']['failed_phases'][0]['verified_prefix_bytes'], 2555904)


if __name__ == '__main__':
    unittest.main()
