"""Offline gates for the single-family credit pilot/hour. No network or device."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_udp_spike import sample
from test_udp_video import receipts, spill_samples
from udp_fifo_cpu import fifo_cpu
from udp_soak import fifo_log, interval_gate, report, sender_receipt
from udp_video import (GUARD_KEYS, PAYLOAD, PPS, QUEUE_WAIT_KEYS, SOAK_PROFILES,
                       channel_environment, generate, measure, validate)


def video(seconds):
    base, end = receipts()
    timing = dict(max_send_gap_ms=5, max_lag_ms=5, max_burst_ms=1, max_wake_lag_ms=5, control_packets=0)
    rows = [dict(base[0], window=i, elapsed_s=i*5, **timing) for i in range(1, seconds//5 + 1)]
    n = seconds * PPS
    bins = ([416] + [408]*4) * (seconds * 2) + [0]*900
    end.update(seconds=seconds, planned_packets=n, planned_seconds=seconds, sender_seconds=seconds,
               sender_failed=False, tail_ms=.1, received=n, sent=n, bytes=n*PAYLOAD, clock_groups=32,
               missing_ranges=0, longest_missing=0, first_missing=-1, last_missing=-1, timed_out=False,
               drain_ms=1, max_groups_10ms=6, max_groups_100ms=52, sample_count=n//8,
               latency_missing=0, latency_100us=[0, n//8] + [0]*9999,
               latency_p50_ms=.1, latency_p95_ms=.1, latency_p99_ms=.1, latency_p100_ms=.1,
               sent_by_100ms=bins, received_by_100ms=list(bins), **timing)
    log = f'FV_SENDER_POLICY=1,20,1953125,1000000000\nFV_SOAK_SENDER={n//8},{n//8},0,0'
    return rows, end, log


def fixture(folder, seconds=180, family='ipv4'):
    rows, end, policy = video(seconds)
    n = seconds * PPS
    bound, frame, socks = (3972, 1312, 1290) if family == 'ipv4' else (3952, 1332, 1302)
    log = [policy, 'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592',
           f'CORE=26.11.9 MODE={family} MTU=4000 REQUEST={bound} REPLY={bound}',
           'FV_UDP_ROLES=1,1,2,true,true', 'FV_UDP_PEER=524288,0,524288',
           f'FV_HEV_TURNS=0,0,0,1,{n//2},0,0,0,0,0,0,0,0']
    for tag, count in [('BEFORE', 0), ('AFTER', n)]:
        log.extend([f'FV_UDP_PATH_{tag}={1+count},{4004+frame*count},{1+count}',
                    f'FV_UDP_XRAY_{tag}=outbound>>>loopback>>>traffic>>>downlink>>>{bound+count*PAYLOAD}',
                    f'FV_UDP_XRAY_{tag}=inbound>>>hev>>>traffic>>>downlink>>>{bound+24+count*socks}'])
    baseline = spill_samples()[0]['go']
    controls = [dict(kind='start', t=9, swift=9)]
    for t in [*range(seconds+1), seconds+1, seconds+5, seconds+15]:
        state = 'start' if t == 0 else 'end' if t == seconds else 'idle' if t > seconds else 'transfer'
        u = min(t, seconds)
        sent = u * PPS
        grouped = sent // 8
        pauses = [ms*1000000 if u > at else 0 for at, ms in zip((8, 24, 48), (60, 85, 115))]
        wait = int(u > 48)
        spill = 128 * wait
        frame_data = sample(t, state)
        frame_data.update(sent=sent, verified=sent, process=.57*u, sys=.1*u, origin=.05*u, client=.07*u,
                          hev=.09*u, hev_down=sent+1, xray=dict(loopback=bound+PAYLOAD*sent, hev=bound+24+socks*sent))
        g = frame_data['go']
        g.update(baseline)
        g.update(dict.fromkeys(QUEUE_WAIT_KEYS+GUARD_KEYS, 0))
        g.update(group_calls=grouped, group_packets=sent, group_offered=sent, group_scalar=1,
                 read8_calls=1+grouped, read8_packets=1+sent, read8_errors=0, read8_multi=grouped,
                 read8_buffer=False, read8_sockets=1, read8_before=524288, read8_after=524288, read8_failures=0,
                 guard_enabled=True, guard_credit=True, reader_stall=True, reader_ns=pauses,
                 guard_waits=wait, guard_resumed=wait, guard_ns=wait*1000000, guard_max_ns=wait*1000000,
                 pressure64_enabled=False, queue_peak=256 if wait else 8,
                 queue_queued=sent-spill, queue_popped=sent-spill, queue_overflow=wait,
                 spill_started=wait, spill_sent=spill, spill_seen=spill, spill_resumed=wait, spill_peak=spill,
                 peer_writes=sent+1, mb_packets=sent+1, mb_chunks8=grouped+1, mb_eight_plus=grouped,
                 mb_max=8 if u else 1, gc_mark_dedicated_cpu_seconds=.01*u, gc_mark_idle_cpu_seconds=.01*u,
                 go_cpu_total_seconds=u, go_cpu_idle_seconds=.2*u, heap_goal_bytes=1024, heap_scannable_bytes=256,
                 runnable=[u]+[0]*5, gc_pause=[u]+[0]*5)
        log.append('FV_SPIKE=' + json.dumps(frame_data))
        controls.extend([{'kind': 'work', 'from': t+10, 'to': t+10.1, 'socket_us': 50, 'hash_us': 30},
                         dict(kind='ticks', to=t+10, max_s=.01)])
    controls.append(dict(kind='stop', t=seconds+26))
    log.extend('FV_UDP_VIDEO_WINDOW=' + json.dumps(row) for row in rows)
    log.extend(['FV_UDP_VIDEO=' + json.dumps(end), f'PASS embedded UDP mode={family}'])
    (folder/'fanout-spike-control.log').write_text('\n'.join(map(json.dumps, controls)))
    stem = f'fanout-video-{family}-guard'
    (folder/(stem+'.log')).write_text('\n'.join(log))
    (folder/(stem+'.txt')).write_text('0\n')
    for stage in ('before', 'after'):
        (folder/f'{stem}-{stage}.txt').write_text('0 dropped due to full socket buffers\n')


class SoakTest(unittest.TestCase):
    def test_fifo_log_keeps_losses_and_omits_unknown_or_invalid_fields(self):
        counts = fifo_log(dict(sent=5, received=3, lost=2, mbit_s=1.5, note='unknown'),
                          dict(spill_sent=4, spill_seen=3, spill_pending=1, queue_disposed=False,
                               fifo_used='wrong', queue_errors=float('nan')), dict(packets=4, dropped=1))
        self.assertEqual(counts, dict(sent=5, received=3, lost=2, mbit_s=1.5, spill_sent=4,
                                     spill_seen=3, spill_pending=1, packets=4, dropped=1))
        self.assertEqual(fifo_log({'sent': 0}, None, None), {'sent': 0})

    def test_fifo_cpu_nearest_rank_per_clock_and_raw_tail(self):
        for step, allowed in ((1, 36), (5, 7)):
            rows = [(step, 49.9)]*(3600//step-allowed) + [(step, 51)]*allowed
            summary, issues = fifo_cpu(rows+[(.003, 156)], step, 3600)
            self.assertEqual(issues, [])
            self.assertEqual(summary, dict(full_windows=3600//step, full_ge50=allowed, p99_pct=49.9,
                                           raw_peak_pct=156, tail_pct=156))
            self.assertIn(f'{step}s CPU runaway', fifo_cpu(rows+[(.001, 300)], step, 3600)[1])
            rows[0] = (step, 50)
            self.assertIn(f'{step}s CPU p99 limit', fifo_cpu(rows, step, 3600)[1])

    def test_fifo_invalid_clock_or_cpu_cannot_pass(self):
        rows = [(1, 45)]*180
        self.assertTrue(fifo_cpu(rows[:-1], 1, 180)[1])
        self.assertTrue(fifo_cpu([(.01, 299), (1.99, 45)]+rows[2:], 1, 180)[1])
        for cpu in (-1, float('nan'), float('inf'), True):
            with self.assertRaises(ValueError):
                fifo_cpu(rows+[(.01, cpu)], 1, 180)

    def test_fifo_cpu_spike_does_not_remove_delivery_failure(self):
        rows, total, _ = video(3600)
        for i, delta in ((0, 10), (1, -10)):
            for key in ('cpu_pct', 'remaining_cpu_pct'):
                rows[i][key] += delta
        self.assertIn('CPU limit in 1', validate(rows, total, seconds=3600))
        self.assertEqual(validate(rows, total, seconds=3600, fifo=True), [])
        total['passed'] = False
        self.assertIn('inexact delivery', validate(rows, total, seconds=3600, fifo=True))

    def test_retry_counters(self):
        from udp_soak import gather_receipt
        start = dict(gather_enabled=True, gather_calls=0, gather_joined=0, gather_extra=0,
                     gather_ns=0, gather_max=0, read8_calls=1, read8_packets=1, read8_multi=0)
        end = dict(start, gather_calls=10, gather_joined=8, gather_extra=17, gather_ns=900000,
                   gather_max=160000, read8_calls=40, read8_packets=165, read8_multi=24)
        frames = [dict(go=start),dict(go=end)]
        self.assertEqual(gather_receipt(frames,True)['gather_extra'],17)
        with self.assertRaises(ValueError):
            gather_receipt(frames,False)
        for k,v in (('gather_joined',11), ('gather_extra',7), ('gather_extra',57),
                    ('gather_max',1), ('gather_ns',499999), ('gather_ns',609999), ('gather_enabled',False),
                    ('read8_multi',7), ('read8_multi',39), ('read8_packets',97)):
            with self.assertRaises(ValueError):
                gather_receipt([dict(go=start),dict(go=dict(end, **{k:v}))], True)
        # One snapshot can observe the retry completing before read8_multi,
        # extra and elapsed are updated. Only reconcile at the idle boundary.
        mid = dict(start, gather_calls=1, gather_joined=1, read8_calls=2)
        last = dict(end, gather_ns=610000)
        self.assertEqual(gather_receipt([dict(go=g) for g in (start,mid,last)], True)['gather_calls'],10)
        env = dict(FV_MAC_GATHER='1')
        channel_environment(env, 'guard', 'single', credit=True)
        self.assertNotIn('FV_MAC_GATHER',env)

    def test_pilot_raw_replay_and_tamper(self):
        for family in ('ipv4', 'ipv6'):
            profile = 'credit-pilot-' + family
            with self.subTest(family=family), tempfile.TemporaryDirectory() as tmp, patch.dict(
                    os.environ, dict(FV_UDP_CHANNELS='true', FV_SENDER_TRACE='true', FV_SENDER_SLICES='true',
                                     FV_QUEUE_RELIEF=profile), clear=True), contextlib.redirect_stdout(io.StringIO()):
                folder = Path(tmp)
                fixture(folder, family=family)
                self.assertTrue(measure(folder, False, drain=True, recovery=True), (folder/'fanout-video.json').read_text()[-500:])
                self.assertTrue(report(folder, profile), (folder/'fanout-soak.json').read_text()[:250])
                result = json.loads((folder/'fanout-soak.json').read_text())
                self.assertEqual(len(result['reader_completions']), 3)
                self.assertEqual(result['overview']['active']['samples'], 180)
                self.assertEqual(len((folder/'fanout-spike.csv').read_text().splitlines()), 184)
                self.assertFalse(report(folder, 'credit-hour-' + family))
                with (folder/f'fanout-video-{family}-guard.log').open('a') as log:
                    log.write('\n')
                self.assertFalse(report(folder, profile))

    def test_extended_credit_requires_one_worker_receipt(self):
        profile = 'credit-pilot-extended-ipv4'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                os.environ, dict(FV_UDP_CHANNELS='true', FV_SENDER_TRACE='true', FV_SENDER_SLICES='true',
                                 FV_QUEUE_RELIEF=profile), clear=True), contextlib.redirect_stdout(io.StringIO()):
            folder = Path(tmp)
            fixture(folder)
            path = folder / 'fanout-video-ipv4-guard.log'
            original = path.read_text()
            marker = 'FV_CREDIT_EXTENDED_NS=750000000\n'
            for prefix in ('', marker, marker*2, 'FV_CREDIT_EXTENDED_NS=200000000\n'):
                path.write_text(prefix + original)
                self.assertTrue(measure(folder, False, drain=True, recovery=True))
                self.assertEqual(report(folder, profile), prefix == marker)

    def test_fifo_replay_and_accounting(self):
        for variant, family in ((v, f) for v in ('', 'reserve-') for f in ('ipv4', 'ipv6')):
            profile = 'credit-pilot-fifo-' + variant + family
            with tempfile.TemporaryDirectory() as tmp, patch.dict(
                    os.environ, dict(FV_UDP_CHANNELS='true', FV_SENDER_TRACE='true', FV_SENDER_SLICES='true',
                                     FV_QUEUE_RELIEF=profile), clear=True), contextlib.redirect_stdout(io.StringIO()):
                folder = Path(tmp)
                fixture(folder, family=family)
                path = folder / f'fanout-video-{family}-guard.log'
                lines = []
                for line in path.read_text().splitlines():
                    if line.startswith('FV_SPIKE='):
                        frame = json.loads(line.split('=', 1)[1])
                        frame['go'].update(fifo_enabled=True, fifo_used=0, fifo_disposed=0, fifo_rejected=0)
                        frame['go'].update(dict.fromkeys(GUARD_KEYS, 0))
                        line = 'FV_SPIKE=' + json.dumps(frame)
                    lines.append(line)
                body = '\n'.join(lines) + '\n'
                normal = 'FV_SPILL_FIFO=1024,2048,750000000\n'
                reserve = 'FV_SPILL_FIFO=4096,4096,750000000\n'
                marker = reserve if variant else normal
                for prefix in ('', normal, reserve, marker*2):
                    path.write_text(prefix + body)
                    self.assertTrue(measure(folder, False, drain=True, recovery=True))
                    self.assertEqual(report(folder, profile), prefix == marker)
                path.write_text(marker + body.replace('"fifo_rejected": 0', '"fifo_rejected": 1', 1))
                self.assertFalse(measure(folder, False, drain=True, recovery=True))
        env = dict(FV_MAC_SPILL_FIFO='1')
        channel_environment(env, 'guard', 'single', credit=True)
        self.assertNotIn('FV_MAC_SPILL_FIFO', env)

    def test_limits_and_accounting(self):
        self.assertEqual(len(SOAK_PROFILES), 20)
        for seconds, _ in set(SOAK_PROFILES.values()):
            rows, end, log = video(seconds)
            self.assertEqual(validate(rows, end, delivery='channel', seconds=seconds), [])
            with self.assertRaises(ValueError):
                validate(rows, end)
            sender_receipt(log, seconds, rows, end)
            for changed in (dict(latency_missing=1), dict(latency_p50_ms=.09), dict(max_send_gap_ms=1000),
                            dict(received_by_100ms=end['received_by_100ms'][:-1]), dict(sample_count=42),
                            dict(sender_failed=True)):
                with self.assertRaises(ValueError):
                    sender_receipt(log, seconds, rows, dict(end, **changed))
            with self.assertRaises(ValueError):
                sender_receipt(log.replace('=1,20', '=0,20'), seconds, rows, end)
            data = [dict(state='transfer', dt=1, end_s=i+1, cpu_pct=49.99, sent=PPS, received=PPS)
                    for i in range(seconds)]
            data[-1]['state'] = 'end'
            self.assertEqual(interval_gate(data, seconds), [])
            self.assertTrue(interval_gate(data[:3] + data[4:], seconds))
            data[1]['cpu_pct'] = 50
            self.assertIn('CPU limit in sample 2', interval_gate(data, seconds))

    def test_single_guard_environment(self):
        env = dict(FV_MAC_PRESSURE64='1', FV_MAC_READ8_BUFFER='1', GOMAXPROCS='7')
        channel_environment(env, 'guard', 'single', credit=True)
        self.assertEqual(env, dict(FV_MAC_CHANNELS='2', FV_MAC_GROUP='1', FV_MAC_READ8='1',
                                   FV_MAC_CREDIT='1', FV_MAC_READER_STALL='1', FV_MAC_SPILL='1',
                                   FV_MAC_SPILL_GUARD='1', GOMAXPROCS='1'))

    @unittest.skipUnless(shutil.which('swift'), 'Swift required')
    def test_swift_wrap_and_bounded_histogram(self):
        code = generate(True)
        body = code[code.index('#if FV_UDP_SOAK'):code.index('private final class VideoOrigin')]
        script = body + '''
private var starts = SoakStarts()
private var latencies = SoakLatencies()
for g in 0..<20000 {
    if g >= 32 { precondition(starts.deadline(0) == Double(g-32) / 512 + 1.0 / 32) }
    starts.record(Double(g) / 512)
    precondition(starts.began(g) == Double(g) / 512 && starts.began(g+1) == nil)
    latencies.record(starts.began(g), Double(g) / 512 + 0.00029)
}
precondition(starts.max10 == 6 && starts.max100 == 52)
precondition(starts.began(20000-4096) != nil && starts.began(20000-4097) == nil)
latencies.record(starts.began(0), 50)
latencies.record(1, 2.5)
precondition(latencies.count == 20001 && latencies.missing == 1 && latencies.bins[3] == 20000)
precondition(latencies.percentile(99) == 0.3 && latencies.percentile(100) == 1500)
'''
        subprocess.run(['swift', '-D', 'FV_UDP_SOAK', '-'], input=script, text=True, check=True, timeout=60)


if __name__ == '__main__':
    unittest.main()
