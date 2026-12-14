"""No routes or library execution. Check report scope and memory interpretation."""
from pathlib import Path
import unittest

from cpu_replay import prepare
from memory_hour import instrument
from memory_report import schedule, summarize, control
from startup_report import split


class ReportPools(unittest.TestCase):
    def test_slow_first_block_includes_setup_and_does_not_double_count_parallel_waits(self):
        stamps = dict(phase_started=10, client_connect_started=10.1, client_connected=10.4,
                      client_nonce_started=10.4, client_nonce_sent=10.41, client_ready_wait_started=10.41,
                      origin_accept_started=10, origin_accepted=11.2, origin_nonce_read_started=11.22,
                      origin_nonce_read=11.33, origin_ready_signal=11.33, origin_bulk_wait_started=11.332,
                      client_ready_wait_returned=11.336, client_bulk_signal=11.389,
                      origin_bulk_wait_returned=11.39, origin_first_generated=11.391,
                      client_first_read_started=11.419, client_first_recv=11.4198, client_first_verified=11.42)
        phase = dict(startup_uptime_s=stamps, origin_first_block_generated_uptime_s=11.391,
                     phase_start_to_origin_first_block_generated_ms=1391,
                     phase_start_to_connect_ms=400, phase_start_to_first_verified_block_ms=1420,
                     maximum_verified_progress_gap_s=1.02, nonce_to_bulk_ready_ms=989,
                     last_verified_block_timing=dict(client_verified_uptime_s=21.388),
                     nonce_to_last_verified_block_ms=10988, seconds=10, longest_progress_gaps=[])
        result = split(phase)
        self.assertEqual(result['gap_ms'], 1020)
        self.assertEqual(result['connect_ms'], 300)
        self.assertEqual(result['setup_ms'] + result['pre_read_ms'], 83)
        self.assertAlmostEqual(sum(result[k+'_ms'] for k in ('write', 'ready_wait', 'setup',
                               'pre_read', 'recv', 'check')), result['gap_ms'])
        stamps['origin_ready_signal'] = 11.34
        with self.assertRaisesRegex(ValueError, 'clock'):
            split(phase)
        stamps['origin_ready_signal'] = 11.33
        phase['maximum_verified_progress_gap_s'] = .031
        with self.assertRaisesRegex(ValueError, 'verification clock'):
            split(phase)

    def test_startup_samplers_share_the_same_progress_clock(self):
        source = (Path(__file__).parent.parent/'macos_native_tcp_utun_probe.swift').read_text()
        light = instrument(source)
        full = instrument(source, synchronous=True)
        self.assertEqual(full, light.replace('let synchronous = false', 'let synchronous = true'))
        self.assertIn('walkRegions: synchronous || mode == "stopped"', light)
        self.assertIn('if !synchronous && block == 0 {', light)
        self.assertIn('if chunk + 1 == 5 * chunksPerSecond { memory.flushStartup() }', light)
        self.assertEqual(light.count('var latestProgress = nonceStarted'), 1)
        markers = ['let nonceStarted = connectedAt', 'let nonceSent =', 'let readyWaitReturned =',
                   'memory.point(phase, 0, "setup", "ready")', 'let bulkSignal =', 'startBulk.signal()',
                   'memory.point(phase, lower, mode, "begin")', 'try readExactBlock(',
                   'firstReadStarted = timing.readStartedAt', 'memory.flushStartup()', 'row["startup_uptime_s"]']
        positions = [light.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))

    def test_release_scope_covers_both_writes_and_minute_read(self):
        source = (Path(__file__).parent.parent/'macos_native_tcp_utun_probe.swift').read_text()
        hour = prepare(source, uniform_hour=True)
        chunk = hour.split('if (chunk + 1) % (5 * chunksPerSecond) == 0 {', 1)[1]
        scoped = chunk.split('try autoreleasepool {', 1)[1].split('\n                }', 1)[0]
        for marker in ('flow.endAdapterWindow(', 'try sample.report(', 'periodicRuntimeMetrics.append('):
            self.assertEqual(scoped.count(marker), 1)
        comparison = instrument(source)
        self.assertIn('if perWindow {\n                            try autoreleasepool { try writeReport() }',
                      comparison)
        self.assertEqual(comparison.count('try sample.report('), 1)
        self.assertEqual(comparison.count('for chunk in lower..<upper'), 1)
        self.assertNotIn('replayDeadline', comparison)

    def test_same_rss_does_not_imply_same_retained_size(self):
        observations = []
        for i,(phase, blocks, scope, point) in enumerate(schedule()):
            retained = 125 if point=='before_drain' and scope=='quarter' else 0
            observations.append(dict(phase=phase, blocks=blocks, scope=scope, point=point,
                uptime_s=15*i, complete=True, rss_bytes=4096, malloc_in_use_bytes=500+retained,
                malloc_allocated_bytes=4096, malloc_blocks=5, footprint_bytes=4096,
                internal_bytes=4096, compressed_bytes=0))
        self.assertEqual(len(observations), 77)
        result = summarize(observations)
        self.assertEqual([x['freed_bytes'] for x in result], [125,0,125,0])
        self.assertTrue(all(x['after_drain']['rss_bytes']==0 for x in result))
        with self.assertRaisesRegex(ValueError, 'misordered'):
            summarize(observations[1:])
        observations[-1]['uptime_s'] -= 2
        with self.assertRaisesRegex(ValueError, 'idle'):
            summarize(observations)

    def test_receipt_growth_ends_before_release(self):
        samples = [dict(window=w, drained=False, rss=w*2, in_use=w, blocks=w, reserved=4096)
                   for w in range(0,721,180)]
        samples.append(dict(window=720,drained=True,rss=1440,in_use=0,blocks=0,reserved=4096))
        report = control(samples)
        self.assertEqual(report['from_15_to_60']['in_use'], 540)
        self.assertEqual(report['after_drain_vs_start']['in_use'], 0)
        self.assertEqual(report['after_drain_vs_start']['rss'], 1440)
        with self.assertRaisesRegex(ValueError, 'unmatched'):
            control(samples[:-1])


if __name__ == '__main__':
    unittest.main()
