import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from report_macos_transfer import report, TARGET, gap_timing


class TransferReportTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.log = self.folder/'vision-normal/native-tcp-utun.json'
        self.log.parent.mkdir()
        phases = ['first_connection', 'reconnected']
        self.data = dict(
            exact_owned_host_route_restored=True, worker_lifecycle_verified=True,
            exact_transfer_verified=True, vision={'verified': True}, verified_continuity=True,
            expected_phase_seconds={p: 10 for p in phases}, phases=[], windows=[])
        for i, label in enumerate(phases):
            self.data['phases'].append(dict(
                phase=label, seconds=10, mbit_s=TARGET, verified_bytes=52428800,
                origin_first_block_generated_uptime_s=10*i, maximum_verified_progress_gap_s=.1,
                peak_rss_bytes=30*2**20, tcp_client_kernel_tx_retransmit_bytes=0,
                go_runtime_start=dict(gc_cpu_seconds=.1, gc_cycles=4),
                go_runtime_end=dict(gc_cpu_seconds=.12, gc_cycles=5)))
            for n in (5, 10):
                self.data['windows'].append(dict(
                    phase=label, elapsed_s=n, window_s=5, down_packets=1400*n, up_packets=740*n,
                    remaining_cpu_one_core_percent=20.,
                    cpu_one_core_percent=55., hev_cpu_one_core_percent=10.,
                    system_cpu_one_core_percent=40., bridge_backpressure_waits_total=0))

    def read(self):
        self.log.write_text(json.dumps(self.data))
        return report(self.folder)

    def test_control_does_not_subtract_host_cost(self):
        self.data['windows'][0]['remaining_cpu_one_core_percent'] = 76.8994
        self.data['windows'][-1]['remaining_cpu_one_core_percent'] = 50.
        (self.folder/'host-observer.jsonl').write_text(''.join(
            json.dumps(dict(uptime=i+.5, socket_ns=10**7, sha_ns=2*10**6))+'\n' for i in range(20)))
        result = self.read()
        self.assertIn('vision-normal', result['failures'])
        self.assertEqual(result['observer']['at_least_50']['windows'], 2)
        first = result['by_phase']['normal/sustained/first_connection']
        self.assertEqual(result['observer']['highest_decile']['down_pps'], 1400)
        self.assertEqual(first['residual_peak'], 76.8994)
        self.assertEqual(first['gc_cpu_pct'], .2)
        self.assertEqual(first['rss_peak_mib'], 30)
        self.assertEqual(first['residual_ge_50'], 1)

    def test_rate_is_checked_per_phase(self):
        self.assertFalse(self.read()['failures'])
        self.data['phases'][1]['mbit_s'] = 37.19
        self.assertTrue(self.read()['failures'])

    def test_missing_evidence_is_not_a_pass(self):
        self.data['windows'].pop()
        with self.assertRaises(ValueError):
            self.read()
        self.data['phases'].pop()
        with self.assertRaises(ValueError):
            self.read()

    def test_late_origin_cannot_turn_a_stall_into_a_pass(self):
        gap = dict(block_index=25453, gap_s=1.455575,
                   client_previous_progress_uptime_s=1364.587041, client_first_recv_uptime_s=1366.026082,
                   client_verified_uptime_s=1366.042616, origin_generated_uptime_s=1365.784020,
                   origin_scheduled_uptime_s=1364.597586, origin_send_returned_uptime_s=1365.784198)
        self.data['phases'][0].update(maximum_verified_progress_gap_s=gap['gap_s'], longest_progress_gaps=[gap])
        result = self.read()
        self.assertTrue(result['failures'])
        timing, = result['long_gaps']['vision-normal/first_connection']
        self.assertEqual(timing['origin_lateness_ms'], 1186.434)
        self.assertEqual(timing['after_send_ms'], 258.418)

    def test_previously_queued_block(self):
        timing = gap_timing(dict(block_index=623, gap_s=1.941241,
            client_previous_progress_uptime_s=3012.376506, client_first_recv_uptime_s=3012.377058,
            client_verified_uptime_s=3014.317747, origin_generated_uptime_s=3012.353665,
            origin_scheduled_uptime_s=3012.301507, origin_send_returned_uptime_s=3012.353751))
        self.assertEqual(timing['before_generation_ms'], 0)
        self.assertEqual(timing['after_send_ms'], 1941.241)

    def test_incomplete_pair(self):
        self.log.write_text(json.dumps(self.data))
        self.log.parent.rename(self.folder/'transfer-01-control')
        with self.assertRaisesRegex(ValueError, 'incomplete A/B'):
            report(self.folder)


if __name__ == '__main__':
    unittest.main()
