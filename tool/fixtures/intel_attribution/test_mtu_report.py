"""Exercise the actual CPU and control readers with small synthetic receipts."""
import csv
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from mtu_report import ABBA, RATE, WINDOW_BYTES, aggregate, aligned_send, collect, sensitivity, stage, write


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

    def test_grouping_keeps_the_same_mtu_and_checks_both_connections(self):
        names = ('plain', 'group', 'group', 'plain')
        for i, (path, name) in enumerate(zip(self.files, names), 1):
            data = json.loads(path.read_text())
            for phase in data['phases']:
                phase.update(tunnel_mtu=8000, tcp_client_snd_mss=7960, down_packets=16)
            path.write_text(json.dumps(data))
            line = 'FV_HEV_BATCH_STATS=' + json.dumps(dict(
                packets=12, bytes=48000, datagrams=4, groups=3, fallbacks=1, aborts=0,
                waits=0, recoveries=0, cancelled=0)) + '\n'
            path.with_suffix('.log').write_text(line*2 if name=='group' else '')
            path.parents[1].rename(self.root/f'mtu-{i:02d}-{name}')
        report, rows = collect(self.root, True)
        self.assertTrue(report['passed'], report['trials'])
        self.assertEqual(len(rows), 152)
        self.assertEqual(report['sensitivity']['matched_pairs'], 72)
        self.assertEqual(set(report['sensitivity']['by_variant']), set(names))
        for label in ('01-plain', '02-group'):
            (self.root/f'mtu-{label}/vision-normal/native-tcp-utun.log').write_text(line)
        report, rows = collect(self.root, True)
        self.assertEqual(len(rows), 152)
        for name in set(names):
            self.assertFalse(report['by_variant'][name]['passed'])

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

    def test_only_first_and_last_three_minutes_have_scheduled_recoveries(self):
        labels = [stage('first_connection', i, True) for i in range(1,721)]
        expected = [6, 9, 18, 21, 30, 33]
        self.assertEqual([i for i,k in enumerate(labels, 1) if k == 'catchup'],
                         expected + [684+i for i in expected])
        self.assertEqual(labels.count('steady'), 684)
        self.assertEqual(set(labels[36:684]), {'steady'})
        self.assertEqual(stage('reconnected', 1, True), 'reconnected')

    def test_delivered_prefix_before_write_end_needs_both_clocks_and_bytes(self):
        controls = SimpleNamespace(late=[(1,1.9),(1.2,2.1)], direct=[(0,1.5)])
        event = dict(after_write_started_uptime_s=1, after_write_completed_uptime_s=2,
                     tcp_payload_bytes_before=65500, tcp_payload_bytes_after=65536+100)
        phase = dict(interior_reads=dict(block=1, prefix=100, start=1.0005, max_s=1.01),
                     tcp_client_kernel_rx_out_of_order_bytes=0, verified_bytes=2**17,
                     utun_downlink_tcp_payload_bytes_written=2**17, utun_downlink_longest_gaps=[event])
        result = aligned_send(phase, controls)
        self.assertAlmostEqual(result['prefix_observed_within_ms'], .5)
        self.assertEqual(result['write_span_ms'], 1000)
        self.assertEqual(result['timer_late_ms'], 1000)
        self.assertEqual(result['direct_late_ms'], 500)
        for key in ('tcp_client_kernel_rx_out_of_order_bytes','utun_downlink_tcp_payload_bytes_written'):
            self.assertIsNone(aligned_send(dict(phase, **{key:1}), controls))
        for key, value in [('start',.9), ('start',2.1), ('prefix',101), ('block',2), ('max_s',.9)]:
            read = dict(phase['interior_reads'], **{key:value})
            self.assertIsNone(aligned_send(dict(phase, interior_reads=read), controls))

    def test_weight_by_duration_and_independent_sample_count(self):
        _, rows = collect(self.root)
        a = dict(rows[0], seconds=2, cpu_ms=1200, cpu_pct=60, ge50=True, samples=8, control_ms=7)
        b = dict(rows[1], seconds=8, cpu_ms=1600, cpu_pct=20, samples=32, control_ms=2)
        pooled = aggregate([a,b])
        self.assertEqual(pooled['cpu_pct'], 28)
        self.assertEqual(pooled['control_ms'], 3)
        self.assertEqual(pooled['windows_ge50'], 1)

    def test_components_matched_separately_and_status_preserved(self):
        # A1 #1 has the same total work, but the socket cost is 20% higher.
        # B3 #2 differs only in SHA. A4 #3 is exactly on the 10% limit.
        for i, window, socket, digest in [(1,1,600,1400), (3,2,500,1651), (4,3,550,1650)]:
            path = self.files[i-1].parents[1]/'direct.jsonl'
            points = [json.loads(line) for line in path.read_text().splitlines()]
            begin = i*300 + 2 + (window-1)*5
            for point in points:
                if point['kind'] == 'work' and begin <= point['from'] < begin+5:
                    point.update(socket_us=socket, hash_us=digest)
            path.write_text(''.join(json.dumps(r)+'\n' for r in points))
        data = json.loads(self.files[0].read_text())
        data['windows'][0].update(remaining_cpu_one_core_percent=50, cpu_one_core_percent=56)
        data['phases'][0]['cpu_excluding_client_and_origin_percent'] += 20/36
        self.files[0].write_text(json.dumps(data))
        report, rows = collect(self.root)
        s = report['sensitivity']
        self.assertEqual((s['matched_pairs'], s['total_pairs']), (70,72))
        self.assertEqual(s['by_mtu']['4000']['outside_adapter_ms_per_25mib'], 1220)
        self.assertEqual(s['lower_outside_adapter_pairs'], 0)
        self.assertEqual(s['change_pct_8000_vs_4000']['outside_adapter_ms_per_25mib'], 0)
        self.assertFalse(report['passed'])
        self.assertEqual(len(rows), 152)
        self.assertEqual(report['by_mtu']['4000']['groups']['first_connection']['windows_ge50'], 1)
        pairs = [(r['trial_4000'],r['trial_8000'],r['window']) for r in s['pairs']]
        self.assertNotIn(('mtu-01-4000','mtu-02-8000',1), pairs)
        self.assertNotIn(('mtu-04-4000','mtu-03-8000',2), pairs)
        self.assertIn(('mtu-04-4000','mtu-03-8000',3), pairs)
        self.assertNotIn('outside_adapter_ms', rows[0])

    def test_speed_limit_and_zero_matches(self):
        _, rows = collect(self.root)
        for row in rows:
            if row['mtu'] == 8000:
                row['mbit_s'] *= 1.06
        self.assertEqual(sensitivity(self.root, rows)['matched_pairs'], 0)
        rows[0]['mbit_s'] = RATE * 1.06 / 1.05
        self.assertEqual(sensitivity(self.root, rows)['matched_pairs'], 1)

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
        self.assertIn('unavailable', report['sensitivity'])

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
