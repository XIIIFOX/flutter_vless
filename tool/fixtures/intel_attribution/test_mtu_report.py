"""Exercise the actual CPU and control readers with small synthetic receipts."""
import csv
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from mtu_report import ABBA, RATE, WINDOW_BYTES, aggregate, collect, stage, write


def fixture(root, number, mtu):
    base = number * 300
    folder = root/f'mtu-{number:02d}-{mtu}'
    vision = folder/'vision-normal'
    vision.mkdir(parents=True)
    control = [dict(kind='start', t=base, swift=base), dict(kind='ticks', n=20000)]
    for i in range(200):
        control.append(dict(kind='direct', blocks=80*(i+1)))
        for offset in (0, .25, .5, .75):
            control.append({'kind': 'work', 'from': base+i+offset, 'socket_us': 500, 'hash_us': 1500})
    control.append(dict(kind='stop', t=base+200, blocks=16000, peak_gap=.1))
    (folder/'direct.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in control))
    (folder/'direct.json').write_text(json.dumps(dict(seconds=200, bytes=200*WINDOW_BYTES//5,
                                                     mbit_s=RATE, max_gap_s=.1)))
    phases, windows, adapter = [], [], []
    for label, count, start in [('first_connection', 36, base+2), ('reconnected', 2, base+185)]:
        phases.append(dict(phase=label, tunnel_mtu=mtu, tcp_client_snd_mss=mtu-40,
            qualified=True, failed=False, verified_bytes=count*WINDOW_BYTES,
            tcp_client_kernel_rx_bytes=count*WINDOW_BYTES, tcp_client_kernel_rx_out_of_order_bytes=0,
            tcp_client_kernel_tx_retransmit_bytes=0, send_retries_total=0, peak_rss_bytes=26*1024**2,
            mbit_s=RATE, seconds=count*5, maximum_verified_progress_gap_s=.1,
            last_verified_block_timing=dict(client_verified_uptime_s=start+count*5),
            nonce_to_bulk_ready_ms=0, nonce_to_last_verified_block_ms=count*5000,
            origin_first_block_generated_uptime_s=start,
            phase_start_to_origin_first_block_generated_ms=0, phase_start_to_connect_ms=0,
            longest_progress_gaps=[], cpu_excluding_client_and_origin_percent=30,
            go_runtime_start=dict(elapsed_s=0, gc_cpu_seconds=0), go_runtime_windows=[],
            go_runtime_end=dict(elapsed_s=count*5, gc_cpu_seconds=.01)))
        for w in range(1, count+1):
            windows.append(dict(phase=label, window_s=5, elapsed_s=w*5, mbit_s=RATE, verified_bytes=WINDOW_BYTES,
                cpu_one_core_percent=36, client_cpu_one_core_percent=5, origin_cpu_one_core_percent=1,
                remaining_cpu_one_core_percent=30, hev_cpu_one_core_percent=8, system_cpu_one_core_percent=20,
                up_packets=4000*w, down_packets=8000*w, involuntary_context_switches=500,
                maximum_verified_progress_gap_s=.1, rss_bytes=26*1024**2, bridge_backpressure_waits_total=0))
            adapter.append(dict(phase=label, window=w, read_cpu_ms=200, write_cpu_ms=80,
                                read_batches=900, write_batches=1000))
    (vision/'adapter.json').write_text(json.dumps(adapter))
    path = vision/'native-tcp-utun.json'
    path.write_text(json.dumps(dict(phases=phases, windows=windows, runner_arch='x86_64', probe_status=0,
        expected_phase_seconds=dict(first_connection=180, reconnected=10), verified_continuity=True,
        vision=dict(verified=True), worker_lifecycle_verified=True, exact_owned_host_route_restored=True,
        exact_transfer_verified=True, core_memory_policy_verified=True, runtime_variant_verified=True,
        throughput_and_gap_verified=True)))
    return path


class StudyTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = [fixture(self.root, i, mtu) for i, mtu in enumerate(ABBA, 1)]

    def test_schedule_and_coverage(self):
        report, rows = collect(self.root)
        self.assertTrue(report['passed'], report['trials'])
        self.assertEqual(len(rows), 152)
        self.assertEqual([i for i in range(1,37) if stage('first_connection', i)=='catchup'],
                         [6, 9, 18, 21, 30, 33])
        g = report['by_mtu']['8000']['groups']
        self.assertEqual([g[k]['windows'] for k in ('steady','slow','intermediate','catchup','reconnected')],
                         [36,12,12,12,4])
        self.assertEqual(g['first_connection']['bytes'], 2*943718400)
        self.assertEqual(g['catchup']['cpu_ms_per_25mib'], 1500)
        self.assertEqual(g['catchup']['down_packets'], 12*8000)
        self.assertEqual(g['reconnected']['adapter_pct'], 5.6)

    def test_weight_by_duration_and_independent_sample_count(self):
        _, rows = collect(self.root)
        a = dict(rows[0], seconds=2, cpu_ms=1200, cpu_pct=60, ge50=True, samples=8, control_ms=7)
        b = dict(rows[1], seconds=8, cpu_ms=1600, cpu_pct=20, samples=32, control_ms=2)
        pooled = aggregate([a,b])
        self.assertEqual(pooled['cpu_pct'], 28)
        self.assertEqual(pooled['control_ms'], 3)
        self.assertEqual(pooled['windows_ge50'], 1)

    def test_failures_preserved_including_reconnect(self):
        data = json.loads(self.files[1].read_text())
        data['phases'][0]['tcp_client_snd_mss'] = 3960
        data['windows'][5]['maximum_verified_progress_gap_s'] = 1
        data['windows'][-1].update(remaining_cpu_one_core_percent=50, cpu_one_core_percent=56)
        data['phases'][1]['cpu_excluding_client_and_origin_percent'] = 40
        self.files[1].write_text(json.dumps(data))
        prefix = self.root/'out'/'study'
        with redirect_stdout(io.StringIO()):
            self.assertFalse(write(self.root, prefix))
        with prefix.with_suffix('.csv').open() as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 152)
        report = json.loads(prefix.with_suffix('.json').read_text())
        issues = ' '.join(report['trials']['mtu-02-8000']['issues'])
        self.assertIn('MTU/MSS', issues)
        self.assertIn('#6: gap', issues)
        self.assertIn('reconnected #2: CPU', issues)
        self.assertTrue(report['by_mtu']['4000']['passed'])
        self.assertFalse(report['by_mtu']['8000']['passed'])

    def test_incomplete_arm_cannot_look_faster(self):
        data = json.loads(self.files[0].read_text())
        data['phases'][0]['verified_bytes'] -= 1
        self.files[0].write_text(json.dumps(data))
        self.files[1].unlink()
        report, rows = collect(self.root)
        self.assertFalse(report['passed'])
        self.assertEqual(len(rows), 76)
        self.assertFalse(report['by_mtu']['4000']['complete'])
        self.assertFalse(report['by_mtu']['8000']['groups'])

    def test_schedule_and_rate_mismatch_keep_raw_windows(self):
        (self.root/'recovery.txt').write_text('window-368\n')
        data = json.loads(self.files[0].read_text())
        data['phases'][0]['mbit_s'] = 40
        self.files[0].write_text(json.dumps(data))
        report, rows = collect(self.root)
        self.assertFalse(report['passed'])
        self.assertEqual(len(rows), 152)
        issues = ' '.join(report['trials']['mtu-01-4000']['issues'])
        self.assertIn('window-368', issues)
        self.assertIn('phase rate', issues)


if __name__ == '__main__':
    unittest.main()
